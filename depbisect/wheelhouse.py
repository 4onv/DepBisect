"""Filename-only inventory of local wheels; no archive reads or execution."""


def inventory(good, bad, directory):
    """Return required pin records and their matching wheel filenames."""
    from .core import canonical
    try:
        from packaging.utils import InvalidWheelFilename, parse_wheel_filename
        from packaging.version import InvalidVersion, Version
    except ImportError:
        raise ValueError("check-wheelhouse needs packaging; install depbisect-cli[pep440]") from None

    found, ignored = {}, []
    for path in sorted(directory.iterdir(), key=lambda entry: entry.name):
        if not path.name.lower().endswith(".whl"):
            continue
        if not path.is_file():
            ignored.append(path.name)
            continue
        try:
            name, version, _, _ = parse_wheel_filename(path.name)
        except InvalidWheelFilename:
            ignored.append(path.name)
            continue
        found.setdefault((canonical(name), version), []).append(path.name)

    required = {}
    for side, pins in (("good", good), ("bad", bad)):
        for name, text in pins.items():
            try:
                version = Version(text)
            except InvalidVersion:
                raise ValueError(f"invalid PEP 440 version in {canonical(name)}=={text}") from None
            key = canonical(name), version
            entry = required.setdefault(key, {"name": key[0], "version": str(version), "snapshots": []})
            entry["snapshots"].append(side)

    entries = []
    for key, entry in sorted(required.items(), key=lambda pair: pair[0]):
        entries.append({**entry, "wheels": found.get(key, [])})
    missing = [entry for entry in entries if not entry["wheels"]]
    return {"required": entries, "missing": missing, "ignored_wheel_filenames": ignored,
            "note": "Wheel filename presence only; compatibility and integrity have not been verified."}
