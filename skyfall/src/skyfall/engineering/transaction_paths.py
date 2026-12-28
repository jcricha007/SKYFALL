"""Reject existing transaction paths before adopting any data for cleanup."""


def require_new_paths(*paths):
    for path in paths:
        if path.exists() or path.is_symlink():
            raise ValueError('Transaction path already exists: ' + str(path))
