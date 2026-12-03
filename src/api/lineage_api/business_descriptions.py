"""Read verified business descriptions for canonical column identities."""
import sqlite3


def column_descriptions(conn: sqlite3.Connection, column_ids: set[str]) -> dict[str, str]:
    if not column_ids or conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='data_model_column_mapping'"
    ).fetchone() is None:
        return {}
    descriptions = {}
    ordered_ids = sorted(column_ids)
    for offset in range(0, len(ordered_ids), 400):
        batch = ordered_ids[offset:offset + 400]
        marks = ','.join('?' for column_id in batch)
        descriptions.update(conn.execute(
            f"""SELECT m.column_id, m.business_description
                FROM data_model_column_mapping m
                JOIN canonical_column c ON c.column_id=m.column_id
                WHERE m.mapping_status='MATCHED' AND m.business_description IS NOT NULL
                  AND m.column_id IN ({marks})""",
            batch,
        ))
    return descriptions