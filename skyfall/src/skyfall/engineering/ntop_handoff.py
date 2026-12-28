"""Legacy duplicate-key parser used by captured simulation sources."""

def _unique(pairs):
    document = {}
    for key, value in pairs:
        if key in document:
            raise ValueError('Duplicate handoff JSON key: ' + key)
        document[key] = value
    return document

