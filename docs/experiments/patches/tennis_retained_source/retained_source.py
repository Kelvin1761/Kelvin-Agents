"""Bounded, receipt-verified raw JSON for isolated diagnostic projections."""
from shared_wong_choi.sqlite_payload_archive import read_payload, PayloadArchiveLimit


def raw_json(conn, row_id, stored, max_bytes):
    if stored is None:
        raise PayloadArchiveLimit('inline source exceeds byte budget')
    body = read_payload(conn, 'raw_response', row_id, stored, max_bytes=max_bytes)
    size = len(body.encode('utf-8'))
    if size > max_bytes:
        raise PayloadArchiveLimit('inline source exceeds byte budget')
    valid = bool(body) and bool(conn.execute('SELECT json_valid(?)', (body,)).fetchone()[0])
    return body, size, valid
