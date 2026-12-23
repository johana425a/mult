"""The learner's keys lie on the disk sealed for the signed-in Windows account."""
import base64
import json
import os

import pytest

from deeptutor.services.codex_auth.contracts import CodexCredentials
from deeptutor.services.codex_auth.storage import CodexCredentialStore
from deeptutor.services.config.model_catalog import ModelCatalogService, redact_catalog_secrets
from deeptutor.services.config.runtime_settings import RuntimeSettingsService
from deeptutor.services.config.settings_draft import SettingsDraftService
from deeptutor.services.workspace.snapshot import build_snapshot
from deeptutor.utils import secret_files

KEY = "sk-the-learners-own-key"


@pytest.fixture
def account(monkeypatch):
    """A stand-in for Windows: only the account that sealed a value opens it."""
    signed_in = {"as": "learner"}

    def protect(text, *, decrypt=False):
        if not decrypt:
            return base64.b64encode(f"{signed_in['as']}:{text}".encode()).decode()
        owner, _, value = base64.b64decode(text).decode().partition(":")
        if owner != signed_in["as"]:
            raise OSError("Key not valid for use in specified state.")
        return value

    monkeypatch.setattr(secret_files, "_protect", protect)
    monkeypatch.setattr(secret_files, "_can_seal", lambda: True)
    secret_files._open.cache_clear()
    yield signed_in
    secret_files._open.cache_clear()


def catalog_with(key):
    connection = {"id": "conn-1", "provider": "openai", "name": "OpenAI", "api_key": key,
                  "base_url": "https://api.example.invalid/v1", "extra_headers": {"X-Team": key}}
    profile = {"id": "p1", "connection_id": "conn-1", "binding": "openai",
               "models": [{"id": "m1", "name": "m", "model": "m", "max_tokens": "8192"}]}
    return {"version": 1, "connections": [connection], "services": {"llm": {"profiles": [profile]}}}


def keys_of(catalog):
    connection, profile = catalog["connections"][0], catalog["services"]["llm"]["profiles"][0]
    return connection["api_key"], connection["extra_headers"], profile.get("api_key")


def test_the_model_catalog_holds_no_readable_key(account, tmp_path):
    path = tmp_path / "model_catalog.json"
    ModelCatalogService(path).save(catalog_with(KEY))
    on_disk = path.read_text(encoding="utf-8")
    assert KEY not in on_disk
    assert '"max_tokens": "8192"' in on_disk

    assert keys_of(ModelCatalogService(path).load()) == (KEY, {"X-Team": KEY}, KEY)
    assert path.read_text(encoding="utf-8") == on_disk, "reading must not write"
    shown = build_snapshot(tmp_path)["models"]["llm"]["profiles"][0]
    assert shown["credential_configured"] is True


def test_a_file_from_an_earlier_version_is_sealed_when_it_is_read(account, tmp_path):
    path = tmp_path / "model_catalog.json"
    path.write_text(json.dumps(catalog_with(KEY)), encoding="utf-8")
    assert keys_of(ModelCatalogService(path).load())[0] == KEY
    assert KEY not in path.read_text(encoding="utf-8")

    # Someone types a new key into the file by hand: it counts, and is sealed.
    edited = json.loads(path.read_text(encoding="utf-8"))
    edited["connections"][0]["api_key"] = "sk-new"
    path.write_text(json.dumps(edited), encoding="utf-8")
    assert keys_of(ModelCatalogService(path).load())[::2] == ("sk-new", "sk-new")
    assert "sk-new" not in path.read_text(encoding="utf-8")


def test_a_key_of_another_account_is_asked_for_and_not_lost(account, tmp_path):
    path = tmp_path / "model_catalog.json"
    service = ModelCatalogService(path)
    service.save(catalog_with(KEY))
    sealed = json.loads(path.read_text(encoding="utf-8"))["connections"][0]["api_key_protected"]

    account["as"] = "somebody else"
    secret_files._open.cache_clear()
    foreign = service.load()
    assert keys_of(foreign) == ("", {}, "")
    assert sealed not in json.dumps(redact_catalog_secrets(foreign))
    service.save(foreign)
    account["as"] = "learner"
    assert keys_of(service.load())[0] == KEY

    account["as"] = "somebody else"
    secret_files._open.cache_clear()
    service.update(lambda catalog: catalog["connections"][0].update(api_key="sk-their-own"))
    assert keys_of(service.load())[0] == "sk-their-own"
    assert sealed not in path.read_text(encoding="utf-8")


def test_the_other_settings_hold_no_readable_key_either(account, tmp_path):
    draft = SettingsDraftService(tmp_path / "settings_draft.json")
    draft.save({"catalog": catalog_with(KEY), "extensions": {"parsing": {"api_token": KEY}}})
    assert keys_of(draft.load()["catalog"])[0] == KEY
    assert draft.load()["extensions"] == {"parsing": {"api_token": KEY}}

    settings = RuntimeSettingsService(tmp_path, process_env={})
    settings.save_pageindex({"api_key": KEY})
    settings.save_mineru({"mode": "cloud", "api_token": KEY})
    (tmp_path / "ima.json").write_text(json.dumps({"client_id": "c", "api_key": KEY}), "utf-8")
    assert settings.load_pageindex()["api_key"] == KEY
    assert settings.load_mineru()["api_token"] == KEY
    assert settings.load_ima()["api_key"] == KEY

    for path in tmp_path.rglob("*.json"):
        assert KEY not in path.read_text(encoding="utf-8"), path.name


def test_no_settings_file_loses_a_key_of_another_account(account, tmp_path):
    settings = RuntimeSettingsService(tmp_path, process_env={})
    settings.save_pageindex({"api_key": KEY})
    settings.save_ima({"client_id": "c", "api_key": KEY})
    settings.save_mineru({"mode": "cloud", "api_token": KEY})
    settings.save_integrations({"pocketbase_admin_password": KEY})
    names = ("pageindex", "ima", "document_parsing", "integrations")
    files = {name: settings.path_for(name) for name in names}
    before = {name: path.read_text(encoding="utf-8") for name, path in files.items()}

    def keys():
        return (
            settings.load_pageindex()["api_key"],
            settings.load_ima()["api_key"],
            settings.load_mineru()["api_token"],
            settings.load_integrations()["pocketbase_admin_password"],
        )

    account["as"] = "somebody else"
    secret_files._open.cache_clear()
    assert keys() == ("", "", "", "")
    after = {name: path.read_text(encoding="utf-8") for name, path in files.items()}
    assert after == before, "reading must not write"
    # Other settings of the same file are changed, the key is not mentioned.
    settings.save_ima({**settings.load_ima(), "client_id": "d"})
    settings.save_mineru({**settings.load_mineru(), "mode": "local"})
    settings.save_document_parsing(settings.load_document_parsing())
    settings.save_pageindex({**settings.load_pageindex(), "api_key": "sk-their-own"})
    assert keys() == ("sk-their-own", "", "", "")

    account["as"] = "learner"
    secret_files._open.cache_clear()
    assert keys() == ("", KEY, KEY, KEY)
    assert settings.load_ima()["client_id"] == "d"
    assert settings.load_mineru()["mode"] == "local"
    settings.save_ima({"client_id": "d", "api_key": ""})  # removed on purpose
    assert settings.load_ima()["api_key"] == ""


def test_a_chatgpt_sign_in_is_sealed_and_an_earlier_one_goes_on(account, tmp_path):
    store = CodexCredentialStore(tmp_path)
    signed_in = store.commit_credentials(
        CodexCredentials(1, KEY + "-a", KEY + "-r", KEY + "-i", "account", 9_999_999_999, 0), 0
    )
    assert KEY not in store.credentials_path.read_text(encoding="utf-8")
    assert store.load_credentials() == signed_in

    store.credentials_path.write_text(json.dumps(signed_in.to_dict()), encoding="utf-8")
    assert store.load_credentials() == signed_in
    assert KEY not in store.credentials_path.read_text(encoding="utf-8")


def test_the_move_from_an_earlier_version_seals_only_what_somebody_opens_again(account, tmp_path):
    """Every document of SEALED_DOCUMENTS, sealed as the move does it, gives its key to its reader."""
    settings = RuntimeSettingsService(tmp_path, process_env={})
    sign_in = CodexCredentials(1, KEY, KEY + "-r", KEY + "-i", "account", 9_999_999_999, 0)
    documents = {
        "model_catalog.json": (
            catalog_with(KEY),
            lambda path: keys_of(ModelCatalogService(path).load())[0],
        ),
        "settings_draft.json": (
            {"catalog": catalog_with(KEY)},
            lambda path: keys_of(SettingsDraftService(path).load()["catalog"])[0],
        ),
        "mineru.json": ({"mode": "cloud", "api_token": KEY}, lambda _: settings.load_mineru()["api_token"]),
        "document_parsing.json": (
            {"engine": "mineru", "engines": {"mineru": {"api_token": KEY}}},
            lambda _: settings.load_mineru()["api_token"],
        ),
        "integrations.json": (
            {"pocketbase_admin_password": KEY},
            lambda _: settings.load_integrations()["pocketbase_admin_password"],
        ),
        "pageindex.json": ({"api_key": KEY}, lambda _: settings.load_pageindex()["api_key"]),
        "ima.json": ({"client_id": "c", "api_key": KEY}, lambda _: settings.load_ima()["api_key"]),
        "lightrag_server.json": (
            {"base_url": "http://127.0.0.1:9621", "api_key": KEY},
            lambda _: settings.load_lightrag_server()["api_key"],
        ),
    }
    for name, (document, key) in documents.items():
        path = tmp_path / name
        path.write_text(json.dumps(secret_files.seal(document)), encoding="utf-8")
        assert KEY not in path.read_text(encoding="utf-8"), name
        assert key(path) == KEY, name
        for file in tmp_path.glob("*.json"):
            file.unlink()

    store = CodexCredentialStore(tmp_path)
    generation = store.commit_credentials(sign_in, 0).generation
    moved = secret_files.seal({**sign_in.to_dict(), "generation": generation})
    store.credentials_path.write_text(json.dumps(moved), encoding="utf-8")
    assert store.load_credentials().access_token == KEY
    assert secret_files.SEALED_DOCUMENTS == {*documents, store.credentials_path.name}


@pytest.mark.skipif(os.name == "nt", reason="Windows seals")
def test_without_windows_the_files_stay_as_they_were(tmp_path):
    path = tmp_path / "model_catalog.json"
    ModelCatalogService(path).save(catalog_with(KEY))
    assert "_protected" not in path.read_text(encoding="utf-8")
    assert keys_of(ModelCatalogService(path).load())[0] == KEY


@pytest.mark.skipif(os.name != "nt", reason="needs Windows DPAPI")
def test_windows_itself_seals_and_opens_a_key(tmp_path):
    path = tmp_path / "model_catalog.json"
    ModelCatalogService(path).save(catalog_with(KEY))
    assert KEY not in path.read_text(encoding="utf-8")
    assert keys_of(ModelCatalogService(path).load()) == (KEY, {"X-Team": KEY}, KEY)
