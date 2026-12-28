import re


LIST_HEADINGS = (("T", "tests to implement"), ("F", "flows to test"))
ITEM_RE = re.compile(r"^ ?(?:[-*+]|\d+[.)])\s+(?:\[[ xX]\]\s*)?(\S.*)$")
NO_LISTS = ('Not started: the description needs two lists, under "Tests to implement" and "Flows to test". '
            "Add them and the dispatcher starts it.")


def checklist(description):
    found = {prefix: [] for prefix, _ in LIST_HEADINGS}
    headings = {heading: prefix for prefix, heading in LIST_HEADINGS}
    section = None
    for line in description.splitlines():
        title = line.strip().strip("#*_ ").rstrip(":").strip("*_ ").lower()
        item = ITEM_RE.match(line)
        if title in headings:
            section = headings[title]
        elif item and section:
            found[section].append(item.group(1).strip())
        elif line.strip() and not line[0].isspace():
            section = None
    if not all(found.values()):
        return []
    return [(f"{prefix}{number}", text) for prefix, _ in LIST_HEADINGS
            for number, text in enumerate(found[prefix], 1)]
