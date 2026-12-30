# YDNS CNAME for Home Assistant

[![Validate](https://github.com/cjkoenig/ha-ydns/actions/workflows/validate.yml/badge.svg)](https://github.com/cjkoenig/ha-ydns/actions/workflows/validate.yml)
[![HACS Custom](https://img.shields.io/badge/HACS-Custom-41BDF5.svg)](https://hacs.xyz/)

A Home Assistant custom integration to create, edit and delete **CNAME records**
in your [YDNS](https://ydns.io/) DNS zones directly from the Home Assistant UI,
using the YDNS API v2.

Typical use: you already point `example.net` at your home (for example with
YDNS DynDNS) and want `git.example.net`, `nas.example.net`, … as aliases
without opening the YDNS web interface.

> This is an independent community project. It is not affiliated with or
> endorsed by YDNS or Home Assistant.

**Deutsche Kurzanleitung:** [siehe unten](#kurzanleitung-deutsch).

## Features

- Lists the DNS zones your API key can access and the CNAME records in them.
- Creates CNAME records (name, target, TTL) with validation: no CNAME at the
  zone apex, no IP address as target, simple loop detection within the zone.
- Edits and deletes **only** CNAME records that this integration created itself.
- Every other record (A, AAAA, MX, TXT, NS, existing CNAMEs, DynDNS hosts) is
  strictly read-only. A new name that already exists with any record type is
  rejected; nothing is ever overwritten.
- UI in English and German. No YAML, no extra Python packages, no entities.

## Requirements

- Home Assistant 2026.12 or newer.
- A YDNS account with at least one DNS zone in which you have the **owner** or
  **editor** role (primary zone). Read-only and secondary zones can be viewed
  but not changed.
- A YDNS **API key** (Account → API keys at ydns.io).

## Quick start

### 1. Install

**With HACS (recommended)**

1. HACS → ⋮ → *Custom repositories* → add `https://github.com/cjkoenig/ha-ydns`,
   category *Integration*.
2. Search for **YDNS CNAME** in HACS and download it.
3. Restart Home Assistant.

**Manually**

1. Download the latest release and copy `custom_components/ydns` to
   `/config/custom_components/ydns` (the file
   `/config/custom_components/ydns/manifest.json` must exist).
2. Restart Home Assistant.

### 2. Set up

1. Settings → Devices & services → *Add integration* → **YDNS CNAME**.
2. Paste your YDNS API key. It is checked with a read-only request; nothing is
   changed at YDNS.

### 3. Create your first CNAME

1. Settings → Devices & services → YDNS CNAME → **Configure**.
2. Select the zone, e.g. `example.net`.
3. Choose **Add CNAME** and enter for example:
   - Name: `git`
   - Target: `example.net.` (pre-filled with the zone name)
   - TTL: `300`
4. Submit. This creates `git.example.net.` → `example.net.`.
   DNS resolvers may need a few minutes to see the change. No restart is needed.

From the same menu you can **show** all CNAMEs of the zone (managed and
protected ones are listed separately), **edit** or **delete** your own
CNAMEs (deletion needs an explicit confirmation), or switch to another zone.

Names may be relative to the zone (`git`, `git.lab`) or absolute with a
trailing dot (`git.example.net.`). Internationalized names are converted to
punycode.

To change the API key: integration entry menu (⋮) → **Reconfigure**.

## How records are protected

- When this integration creates a record, it stores the record id and a
  fingerprint (name, type, target, TTL, status, modification time) in Home
  Assistant's storage (`.storage/ydns.<entry_id>.cnames`).
- A record counts as *managed* only while it still matches that fingerprint.
  If it was changed anywhere else (YDNS web UI, another client), it becomes
  read-only.
- Before every edit or delete the zone and its records are fetched again and
  re-checked.
- If the tracking file is missing or cannot be read or written, all records are
  treated as protected and writes are disabled.
- Failed write requests are never retried automatically. After a connection
  error the change may still have been applied: check the YDNS web interface
  before trying again.
- The YDNS API has no conditional (atomic) writes. Avoid changing the same
  record through other clients at the same time.
- Removing the integration does **not** delete any DNS record. A new
  installation (new config entry) cannot edit records created by an old one;
  those simply stay read-only. Include `.storage` in your backups.

## Privacy and network

- Only `https://ydns.io/api/v2` is contacted, and only while you use the
  setup or Configure dialogs. There is no background polling.
- The API key is sent as a bearer token, never in URLs or logs. Home Assistant
  stores it unencrypted in its config entry under `.storage`, so protect your
  configuration folder and backups.

## Troubleshooting

- *Invalid API key*: create a regular API key at ydns.io and enter it via
  Reconfigure.
- *No write permission*: you need the owner or editor role in a primary zone.
- Logs: Settings → System → Logs, filter for `custom_components.ydns`.

## Development

```bash
python -m pip install aiohttp
python -m unittest discover -s tests -v
```

The tests run offline against a mocked API; Home Assistant is not required.
API reference: <https://ydns.io/documentation/api/v2>.

## License

[GPL-3.0](LICENSE)

---

## Kurzanleitung (Deutsch)

Die Integration legt in deinen YDNS-Zonen CNAME-Einträge an und kann diese
später bearbeiten oder löschen – direkt aus Home Assistant heraus. Alle
anderen DNS-Einträge bleiben unangetastet.

**Voraussetzungen:** Home Assistant 2026.12 oder neuer, ein YDNS-Konto mit
einer Zone, in der du Owner oder Editor bist, und ein API-Schlüssel.

1. **API-Schlüssel anlegen:** auf ydns.io unter *Mein Konto → API-Schlüssel*.
2. **Installieren:**
   - *HACS:* HACS → ⋮ → *Benutzerdefinierte Repositories* →
     `https://github.com/cjkoenig/ha-ydns`, Kategorie *Integration* →
     **YDNS CNAME** herunterladen → Home Assistant neu starten.
   - *Manuell:* Ordner `custom_components/ydns` aus dem Release nach
     `/config/custom_components/ydns` kopieren → Home Assistant neu starten.
3. **Einrichten:** Einstellungen → Geräte & Dienste → *Integration
   hinzufügen* → **YDNS CNAME** → API-Schlüssel einfügen. Der Schlüssel wird
   nur lesend geprüft.
4. **Ersten CNAME anlegen:** YDNS CNAME → **Konfigurieren** → Zone wählen
   (z. B. `example.net`) → **CNAME hinzufügen** → Name `git`, Ziel
   `example.net.`, TTL `300` → Absenden. Ergebnis: `git.example.net.` →
   `example.net.`. Bis die Änderung überall sichtbar ist, kann es ein paar
   Minuten dauern; ein Neustart ist nicht nötig.
5. **Verwalten:** Im selben Menü kannst du alle CNAMEs anzeigen sowie eigene
   CNAMEs bearbeiten oder (mit Bestätigung) löschen.

**Wichtig:** Bearbeiten und Löschen ist nur für CNAMEs möglich, die diese
Integration selbst angelegt hat und die seitdem nicht anderweitig verändert
wurden. Vorhandene Einträge sind schreibgeschützt; bei Namenskonflikten wird
nichts überschrieben. Beim Entfernen der Integration bleiben alle
DNS-Einträge bei YDNS erhalten.
