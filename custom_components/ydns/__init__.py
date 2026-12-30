"""YDNS CNAME manager for Home Assistant.

Home Assistant imports are kept inside the functions so that the API client
and manager modules can be unit tested without Home Assistant installed.
"""
from __future__ import annotations


async def async_setup_entry(hass, entry):
    from homeassistant.helpers.storage import Store

    from .const import STORAGE_VERSION
    from .manager import CnameManager

    manager = CnameManager(Store(hass, STORAGE_VERSION, f"ydns.{entry.entry_id}.cnames"))
    await manager.load()
    entry.runtime_data = manager
    return True


async def async_unload_entry(hass, entry):
    return True

