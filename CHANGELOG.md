# Changelog

## 1.0.0

Initial release.

- Set up with a YDNS API v2 key (checked read-only); change it via **Reconfigure**.
- CNAME manager under **Configure**: list zones and CNAME records, create,
  edit and delete CNAMEs.
- Fail-closed ownership tracking: only CNAMEs created by this integration and
  unchanged since can be edited or deleted; all other records are read-only.
- English and German UI.
