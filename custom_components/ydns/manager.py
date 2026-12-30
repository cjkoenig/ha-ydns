"""Fail-closed ownership tracking and preflight checks for CNAME writes."""
from __future__ import annotations

import asyncio
from copy import deepcopy
from datetime import datetime, timedelta, timezone

from .api import ApiError, Record, Zone, cname_payload, owner_name, target_name


class CnameManager:
    """Tracks only records created by this installation, never merely discovered ones."""

    def __init__(self, store):
        self.store = store
        self.lock = asyncio.Lock()
        self.managed: dict = {}
        self.blocked_until = None
        self.storage_ready = True

    async def load(self):
        try:
            data = await self.store.async_load()
            if data is not None and not isinstance(data, dict):
                raise ValueError
            if isinstance(data, dict):
                self.managed = data
        except Exception:  # noqa: BLE001 - any storage problem must disable writes
            self.storage_ready = False

    async def _save(self, data):
        try:
            await self.store.async_save(data)
        except Exception as err:
            # Never keep an unpersisted authorization to modify a record.
            raise ApiError("tracking_failed") from err
        self.managed = data

    def is_managed(self, zone: Zone, record: Record) -> bool:
        if not self.storage_ready or not record.is_cname or record.host_id or record.inactive:
            return False
        try:
            records = self.managed.get(zone.id, {})
            if not isinstance(records, dict):
                return False
            return records.get(record.id) == record.fingerprint(zone.name)
        except (ValueError, TypeError, AttributeError):
            return False

    def _unblocked(self):
        if self.blocked_until and datetime.now(timezone.utc) < self.blocked_until:
            raise ApiError("rate_limited")

    async def call(self, operation, *args):
        """Run an API call, honouring a previous HTTP 429 Retry-After."""
        self._unblocked()
        try:
            return await operation(*args)
        except ApiError as err:
            if err.code == "rate_limited":
                self.blocked_until = datetime.now(timezone.utc) + timedelta(seconds=err.retry_after or 900)
            raise

    async def _zone(self, client, zone):
        if not self.storage_ready:
            raise ApiError("tracking_failed")
        current = next((z for z in await self.call(client.zones) if z.id == zone.id), None)
        if current is None or current.name != zone.name:
            raise ApiError("not_found")
        if not current.writable:
            raise ApiError("forbidden")
        return current

    @staticmethod
    def _check(zone, payload, records, except_id=None):
        """Reject name collisions with any record type and simple in-zone CNAME loops."""
        name = owner_name(payload["name"], zone.name)
        destination = target_name(payload["content"]).rstrip(".")
        links = {}
        owners = set()
        for r in records:
            if r.id == except_id:
                continue
            try:
                current = owner_name(r.name, zone.name)
            except ValueError:
                # A noncanonical name cannot safely be assumed nonconflicting.
                raise ApiError("unexpected_response") from None
            owners.add(current)
            if r.is_cname and not r.inactive:
                try:
                    links[current] = target_name(r.content).rstrip(".")
                except ValueError:
                    pass
        if name in owners:
            raise ApiError("conflict")
        links[name] = destination
        seen = set()
        while destination in links:
            if destination == name or destination in seen:
                raise ApiError("cname_loop")
            seen.add(destination)
            destination = links[destination]

    @staticmethod
    def _verify_saved(zone, record, payload):
        """Validate that the returned record is exactly the requested CNAME."""
        try:
            matches = (record.is_cname and not record.host_id and not record.inactive
                       and owner_name(record.name, zone.name) == owner_name(payload["name"], zone.name)
                       and target_name(record.content) == target_name(payload["content"])
                       and record.ttl == payload["ttl"])
        except ValueError:
            matches = False
        if not matches:
            raise ApiError("tracking_failed")

    async def create(self, client, zone, name, target, ttl):
        payload = cname_payload(zone.name, name, target, ttl)
        async with self.lock:
            await self._zone(client, zone)
            records = await self.call(client.records, zone.id)
            self._check(zone, payload, records)
            created = await self.call(client.create, zone.id, payload)
            self._verify_saved(zone, created, payload)
            if any(r.id == created.id for r in records):
                raise ApiError("tracking_failed")
            data = deepcopy(self.managed)
            data.setdefault(zone.id, {})[created.id] = created.fingerprint(zone.name)
            await self._save(data)
            return created

    async def _current(self, client, zone, selected):
        await self._zone(client, zone)
        records = await self.call(client.records, zone.id)
        record = next((r for r in records if r.id == selected.id), None)
        if record is None:
            raise ApiError("not_found")
        if record != selected or not self.is_managed(zone, record):
            raise ApiError("protected")
        return records, record

    async def edit(self, client, zone, selected, name, target, ttl):
        payload = cname_payload(zone.name, name, target, ttl)
        async with self.lock:
            records, record = await self._current(client, zone, selected)
            self._check(zone, payload, records, except_id=record.id)
            updated = await self.call(client.replace, zone.id, record.id, payload)
            self._verify_saved(zone, updated, payload)
            if updated.id != record.id:
                raise ApiError("tracking_failed")
            data = deepcopy(self.managed)
            data[zone.id][record.id] = updated.fingerprint(zone.name)
            await self._save(data)
            return updated

    async def delete(self, client, zone, selected, *, confirmed=False):
        if confirmed is not True:
            raise ApiError("confirmation_required")
        async with self.lock:
            _, record = await self._current(client, zone, selected)
            await self.call(client.delete, zone.id, record.id)
            data = deepcopy(self.managed)
            del data[zone.id][record.id]
            await self._save(data)
