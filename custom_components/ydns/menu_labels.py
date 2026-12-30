"""Explicit localized menu labels, independent of Home Assistant's translation cache."""

_LABELS = {
    "en": {
        "list": "Show CNAME records",
        "add": "Add CNAME",
        "edit_select": "Edit managed CNAME",
        "delete_select": "Delete managed CNAME",
        "init": "Choose another DNS zone",
        "done": "Close",
    },
    "de": {
        "list": "CNAME-Einträge anzeigen",
        "add": "CNAME hinzufügen",
        "edit_select": "Eigenen CNAME bearbeiten",
        "delete_select": "Eigenen CNAME löschen",
        "init": "Andere DNS-Zone wählen",
        "done": "Schließen",
    },
}


def menu_labels(choices, language):
    """Build Home Assistant's explicit step_id -> label mapping."""
    lang = (language or "en").lower().replace("_", "-").split("-")[0]
    labels = _LABELS.get(lang, _LABELS["en"])
    return {choice: labels.get(choice, choice.replace("_", " ")) for choice in choices}
