"""Config flow (API key) and options flow (CNAME manager) for YDNS."""
from __future__ import annotations

import voluptuous as vol

from homeassistant.config_entries import ConfigFlow, OptionsFlow
from homeassistant.core import callback
from homeassistant.helpers import selector
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import ApiError, DnsClient, owner_name
from .const import CONF_API_KEY, DEFAULT_TTL, DOMAIN, MAX_TTL
from .menu_labels import menu_labels


def _dropdown(options):
    return selector.SelectSelector(selector.SelectSelectorConfig(
        options=options, mode=selector.SelectSelectorMode.DROPDOWN))


def _key_schema():
    return vol.Schema({vol.Required(CONF_API_KEY): selector.TextSelector(
        selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD))})


def _label(record):
    return f"{record.name} → {record.content} (TTL {record.ttl})"


async def _validate_key(hass, api_key):
    """Check the key with a read-only request; returns the cleaned key."""
    client = DnsClient(async_get_clientsession(hass), api_key)
    await client.zones()
    return client.token


class YdnsConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        return YdnsOptionsFlow()

    async def async_step_user(self, user_input=None):
        await self.async_set_unique_id(DOMAIN)
        self._abort_if_unique_id_configured()
        errors = {}
        if user_input is not None:
            try:
                key = await _validate_key(self.hass, user_input[CONF_API_KEY])
            except ApiError as err:
                errors["base"] = err.code
            else:
                return self.async_create_entry(title="YDNS CNAME", data={CONF_API_KEY: key})
        return self.async_show_form(step_id="user", data_schema=_key_schema(), errors=errors)

    async def async_step_reconfigure(self, user_input=None):
        entry = self._get_reconfigure_entry()
        errors = {}
        if user_input is not None:
            try:
                key = await _validate_key(self.hass, user_input[CONF_API_KEY])
            except ApiError as err:
                errors["base"] = err.code
            else:
                return self.async_update_reload_and_abort(entry, data_updates={CONF_API_KEY: key})
        return self.async_show_form(step_id="reconfigure", data_schema=_key_schema(), errors=errors)


class YdnsOptionsFlow(OptionsFlow):
    """Interactive CNAME manager. Changes go straight to YDNS; no options are stored."""

    @property
    def _manager(self):
        manager = getattr(self.config_entry, "runtime_data", None)
        if manager is None:
            raise ApiError("not_ready")
        return manager

    def _client(self):
        return DnsClient(async_get_clientsession(self.hass), self.config_entry.data[CONF_API_KEY])

    def _error(self, err):
        return self.async_abort(reason=err.code)

    async def _records(self):
        return await self._manager.call(self._client().records, self._zone.id)

    async def async_step_init(self, user_input=None):
        """Select the DNS zone."""
        try:
            zones = await self._manager.call(self._client().zones)
        except ApiError as err:
            return self._error(err)
        if not zones:
            return self._error(ApiError("no_zones"))
        by_id = {z.id: z for z in zones}
        if user_input is not None:
            chosen = by_id.get(user_input["zone"])
            if chosen is None:
                return self._error(ApiError("not_found"))
            self._zone = chosen
            return await self.async_step_zone_menu()
        options = [selector.SelectOptionDict(value=z.id, label=z.name)
                   for z in sorted(zones, key=lambda x: x.name)]
        field = (vol.Required("zone", default=options[0]["value"])
                 if len(options) == 1 else vol.Required("zone"))
        return self.async_show_form(step_id="init", data_schema=vol.Schema({field: _dropdown(options)}))

    async def async_step_zone_menu(self, user_input=None):
        choices = ["list"]
        try:
            records = await self._records()
            manager = self._manager
        except ApiError as err:
            return self._error(err)
        if self._zone.writable and manager.storage_ready:
            choices.append("add")
            if any(manager.is_managed(self._zone, r) for r in records):
                choices.extend(["edit_select", "delete_select"])
        choices.extend(["init", "done"])
        return self.async_show_menu(
            step_id="zone_menu", menu_options=menu_labels(choices, self.hass.config.language),
            description_placeholders={"zone": self._zone.name})

    async def async_step_done(self, user_input=None):
        return self.async_abort(reason="done")

    async def async_step_list(self, user_input=None):
        if user_input is not None:
            return await self.async_step_zone_menu()
        try:
            records = [r for r in await self._records() if r.is_cname]
            manager = self._manager
        except ApiError as err:
            return self._error(err)
        # Shown separately so pre-existing records are unmistakably protected.
        editable, protected = [], []
        for record in sorted(records, key=lambda r: r.name):
            managed = self._zone.writable and manager.is_managed(self._zone, record)
            (editable if managed else protected).append(_label(record))
        return self.async_show_form(step_id="list", data_schema=vol.Schema({}),
            description_placeholders={
                "zone": self._zone.name,
                "managed": "\n".join("- " + line for line in editable) or "—",
                "protected": "\n".join("- " + line for line in protected) or "—"})

    def _record_form(self, step, values, errors=None):
        return self.async_show_form(step_id=step, errors=errors or {},
            description_placeholders={"zone": self._zone.name},
            data_schema=self.add_suggested_values_to_schema(vol.Schema({
                vol.Required("name"): selector.TextSelector(),
                vol.Required("target", default=self._zone.name + "."): selector.TextSelector(),
                vol.Required("ttl", default=DEFAULT_TTL): selector.NumberSelector(
                    selector.NumberSelectorConfig(min=0, max=MAX_TTL, step=1,
                        mode=selector.NumberSelectorMode.BOX, unit_of_measurement="s")),
            }), values))

    async def async_step_add(self, user_input=None):
        errors = {}
        if user_input is not None:
            try:
                result = await self._manager.create(self._client(), self._zone,
                    user_input["name"], user_input["target"], user_input["ttl"])
            except ApiError as err:
                errors["base"] = err.code
            except ValueError as err:
                errors["base"] = str(err)
            else:
                return self._success("created", result)
        return self._record_form("add", user_input or {}, errors)

    async def _select(self, step, user_input):
        try:
            records = await self._records()
            options = {r.id: r for r in records
                       if self._zone.writable and self._manager.is_managed(self._zone, r)}
        except ApiError as err:
            return self._error(err)
        if not options:
            return self._error(ApiError("no_managed"))
        if user_input is not None:
            record = options.get(user_input["record"])
            if record is None:
                return self._error(ApiError("protected"))
            self._selected = record
            if step == "edit_select":
                return await self.async_step_edit()
            return await self.async_step_delete_confirm()
        return self.async_show_form(step_id=step, data_schema=vol.Schema({
            vol.Required("record"): _dropdown([
                selector.SelectOptionDict(value=r.id, label=_label(r)) for r in options.values()])
        }))

    async def async_step_edit_select(self, user_input=None):
        return await self._select("edit_select", user_input)

    async def async_step_delete_select(self, user_input=None):
        return await self._select("delete_select", user_input)

    async def async_step_edit(self, user_input=None):
        selected = self._selected
        errors = {}
        if user_input is not None:
            try:
                result = await self._manager.edit(self._client(), self._zone, selected,
                    user_input["name"], user_input["target"], user_input["ttl"])
            except ApiError as err:
                errors["base"] = err.code
            except ValueError as err:
                errors["base"] = str(err)
            else:
                return self._success("updated", result)
        try:
            name = owner_name(selected.name, self._zone.name) + "."
        except ValueError:
            return self._error(ApiError("protected"))
        return self._record_form("edit", user_input or {
            "name": name, "target": selected.content, "ttl": selected.ttl}, errors)

    async def async_step_delete_confirm(self, user_input=None):
        errors = {}
        if user_input is not None:
            if user_input.get("confirm") is not True:
                errors["confirm"] = "confirmation_required"
            else:
                try:
                    await self._manager.delete(self._client(), self._zone, self._selected, confirmed=True)
                except ApiError as err:
                    errors["base"] = err.code
                else:
                    return self._success("deleted", self._selected)
        return self.async_show_form(step_id="delete_confirm", errors=errors,
            description_placeholders={"record": _label(self._selected)},
            data_schema=vol.Schema({vol.Required("confirm", default=False): selector.BooleanSelector()}))

    def _success(self, step, record):
        self._result = _label(record)
        return self.async_show_form(step_id=step, data_schema=vol.Schema({}),
                                    description_placeholders={"record": self._result})

    async def _back_to_menu(self, step, user_input):
        if user_input is not None:
            return await self.async_step_zone_menu()
        return self.async_show_form(step_id=step, data_schema=vol.Schema({}),
                                    description_placeholders={"record": self._result})

    async def async_step_created(self, user_input=None):
        return await self._back_to_menu("created", user_input)

    async def async_step_updated(self, user_input=None):
        return await self._back_to_menu("updated", user_input)

    async def async_step_deleted(self, user_input=None):
        return await self._back_to_menu("deleted", user_input)
