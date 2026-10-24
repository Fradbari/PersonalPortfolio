import pytest

from app.backup import BACKUP_PREFIX
from app.drive import apply_drive_retention, get_drive_service, list_backup_files


def test_get_drive_service_returns_none_when_token_missing(tmp_path):
    missing_path = str(tmp_path / "does_not_exist.json")

    service = get_drive_service(missing_path)

    assert service is None


def test_get_drive_service_returns_none_for_directory(tmp_path):
    assert get_drive_service(str(tmp_path)) is None


def test_get_drive_service_returns_none_for_empty_path():
    assert get_drive_service("") is None


class _FakeFilesResource:
    def __init__(self, files, deleted_ids, queries):
        self._files = files
        self._deleted_ids = deleted_ids
        self._queries = queries

    def list(self, q=None, fields=None, orderBy=None):
        self._queries.append(q)
        files = self._files
        # Come Drive: i file cestinati (chiave "trashed") escono solo se la q non li esclude.
        if q and "trashed = false" in q:
            files = [f for f in files if not f.get("trashed", False)]
        return _FakeExecute({"files": files})

    def delete(self, fileId=None):
        return _FakeDelete(fileId, self._deleted_ids)


class _FakeExecute:
    def __init__(self, result):
        self._result = result

    def execute(self):
        return self._result


class _FakeDelete:
    def __init__(self, file_id, deleted_ids):
        self._file_id = file_id
        self._deleted_ids = deleted_ids

    def execute(self):
        self._deleted_ids.append(self._file_id)
        return {}


class _FakeDriveService:
    def __init__(self, files):
        self._files = files
        self.deleted_ids: list[str] = []
        self.queries: list[str] = []

    def files(self):
        return _FakeFilesResource(self._files, self.deleted_ids, self.queries)


def test_apply_drive_retention_deletes_stale_pairs_only():
    files = [
        {"id": "1", "name": f"{BACKUP_PREFIX}20260101_000000.db"},
        {"id": "2", "name": f"{BACKUP_PREFIX}20260101_000000.xlsx"},
        {"id": "3", "name": f"{BACKUP_PREFIX}20260102_000000.db"},
        {"id": "4", "name": f"{BACKUP_PREFIX}20260102_000000.xlsx"},
        {"id": "5", "name": f"{BACKUP_PREFIX}20260103_000000.db"},
        {"id": "6", "name": f"{BACKUP_PREFIX}20260103_000000.xlsx"},
    ]
    service = _FakeDriveService(files)

    deleted = apply_drive_retention(service, "folder123", retention=1)

    assert sorted(deleted) == sorted(
        [
            f"{BACKUP_PREFIX}20260101_000000.db",
            f"{BACKUP_PREFIX}20260101_000000.xlsx",
            f"{BACKUP_PREFIX}20260102_000000.db",
            f"{BACKUP_PREFIX}20260102_000000.xlsx",
        ]
    )
    assert sorted(service.deleted_ids) == ["1", "2", "3", "4"]


def test_apply_drive_retention_ignores_trashed_files():
    # La coppia 03 e' nel cestino: se contasse, con retention=2 la coppia viva 01 verrebbe cancellata.
    files = [
        {"id": "1", "name": f"{BACKUP_PREFIX}20260101_000000.db"},
        {"id": "2", "name": f"{BACKUP_PREFIX}20260101_000000.xlsx"},
        {"id": "3", "name": f"{BACKUP_PREFIX}20260102_000000.db"},
        {"id": "4", "name": f"{BACKUP_PREFIX}20260102_000000.xlsx"},
        {"id": "5", "name": f"{BACKUP_PREFIX}20260103_000000.db", "trashed": True},
        {"id": "6", "name": f"{BACKUP_PREFIX}20260103_000000.xlsx", "trashed": True},
    ]
    service = _FakeDriveService(files)

    deleted = apply_drive_retention(service, "folder123", retention=2)

    assert deleted == []
    assert service.deleted_ids == []
    assert len(service.queries) == 1
    assert "trashed = false" in service.queries[0]


def test_list_backup_files_without_folder_has_no_parents_clause():
    service = _FakeDriveService([])

    list_backup_files(service, "")

    assert service.queries == [f"name contains '{BACKUP_PREFIX}' and trashed = false"]


@pytest.mark.parametrize(
    ("folder_id", "quoted"),
    [
        ("plain123", "plain123"),
        ("fo'ld", "fo\\'ld"),
        # barra rovescia raddoppiata PRIMA dell'apice: a\b'c -> a\\b\'c (ordine inverso darebbe a\\b\\'c)
        ("a\\b'c", "a\\\\b\\'c"),
    ],
)
def test_list_backup_files_escapes_folder_id_in_query(folder_id, quoted):
    service = _FakeDriveService([])

    list_backup_files(service, folder_id)

    assert service.queries == [
        f"name contains '{BACKUP_PREFIX}' and trashed = false and '{quoted}' in parents"
    ]
