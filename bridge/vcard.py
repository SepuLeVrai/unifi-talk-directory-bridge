"""Export directory contacts in vCard 3.0 format without modifying the cache."""


def escape(value):
    value = value.replace("\r\n", "\n").replace("\r", "\n")
    value = "".join(c for c in value if c == "\n" or ord(c) >= 32 and ord(c) != 127)
    return value.replace("\\", "\\\\").replace("\n", "\\n").replace(";", "\\;").replace(",", "\\,")


def fold_line(line):
    """Fold at 75 UTF-8 octets without splitting a code point."""
    chunks = []
    current = ""
    size = 0
    for char in line:
        width = len(char.encode("utf-8"))
        if size + width > 75:
            chunks.append(current)
            current = " "
            size = 1
        current += char
        size += width
    chunks.append(current)
    return "\r\n".join(chunks)


def export_vcf(contacts):
    lines = []
    for contact in contacts:
        name = contact.name or "Unnamed contact"
        lines.extend(["BEGIN:VCARD", "VERSION:3.0",
                      "N:" + escape(contact.last_name) + ";" + escape(contact.first_name) + ";;;",
                      "FN:" + escape(name)])
        if contact.organization:
            lines.append("ORG:" + escape(contact.organization))
        if contact.title:
            lines.append("TITLE:" + escape(contact.title))
        for phone in contact.phones:
            kind = {"mobile": "CELL", "cell": "CELL", "cellular": "CELL",
                    "work": "WORK", "home": "HOME", "fax": "FAX"}.get(phone.label.casefold(), "VOICE")
            lines.append("TEL;TYPE=" + kind + ":" + escape(phone.dial))
        lines.append("END:VCARD")
    return ("\r\n".join(fold_line(line) for line in lines) + ("\r\n" if lines else "")).encode("utf-8")
