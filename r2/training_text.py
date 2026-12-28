"""NYX-Llama-Chat 16ec0bcf • ui/apps/chat/cli/nyx_dataset/diagnostics.py.
Unmodified canonicalization and document hash functions. See NYX-LICENSE.txt.
"""
import hashlib
import json


def canonical_text(value):
    """Remove serialization noise, keep content.

    Byte-order mark, line endings and trailing blank lines are representation.
    Leading indentation, runs of spaces, trailing spaces on a line and every word
    are content and stay.
    """

    text = value.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    return text.rstrip("\n")


def canonical_method(value):
    """A stable string for one method representation.

    A structured representation is re-serialized with sorted keys, so JSON
    formatting and key order cannot change the digest. A textual representation
    is normalized with :func:`canonical_text`.
    """

    if isinstance(value, (dict, list)):
        return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return canonical_text(str(value))


def method_content_hashes(methods):
    """One digest per method, over its canonical representation."""

    return {
        method_id: hashlib.sha256(canonical_method(value).encode("utf-8")).hexdigest()
        for method_id, value in sorted(methods.items())
    }
