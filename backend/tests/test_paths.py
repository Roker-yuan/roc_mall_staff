from app import paths


def test_not_frozen_by_default() -> None:
    assert paths.is_frozen() is False


def test_app_root_points_to_backend() -> None:
    assert (paths.app_root() / "single_port_app.py").exists()


def test_resource_dir_dev_equals_app_root() -> None:
    assert paths.resource_dir() == paths.app_root()


def test_user_data_dir_is_absolute_and_exists() -> None:
    d = paths.user_data_dir()
    assert d.is_absolute()
    assert d.exists()


def test_brand_data_directory_preserves_existing_store(tmp_path):
    assert paths.compatible_data_directory(tmp_path) == tmp_path / "ZHERON"
    assert paths.compatible_data_directory(tmp_path, shop_sync=True) == tmp_path / "ZHERONShopSync"
    (tmp_path / "StaffDeck").mkdir()
    (tmp_path / "ZHERON").mkdir()
    assert paths.compatible_data_directory(tmp_path) == tmp_path / "StaffDeck"
    (tmp_path / "StaffDeckShopSync").mkdir()
    assert paths.compatible_data_directory(tmp_path, shop_sync=True) == tmp_path / "StaffDeckShopSync"


def test_explicit_data_directory_wins(monkeypatch, tmp_path):
    monkeypatch.setenv("ULTRARAG_DATA_DIR", str(tmp_path / "custom"))
    assert paths.user_data_dir() == tmp_path / "custom"
