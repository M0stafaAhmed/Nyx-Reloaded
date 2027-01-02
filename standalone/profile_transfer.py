"""Portable owner history and preferences. Never transfer a raw workstation DB."""
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import sys
import tempfile
from contextlib import closing

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from standalone import install

KEY = "data/nyx/.nyx-profile-v1.json"
MARKER = "nyx_profile_import_sha256"
# Constant column lists also define the only SQL accepted on the destination.
TABLES = {
    "chat_projects": "id name instructions archived created_at updated_at memory_mode",
    "chat_threads": ("id title model_type model_id model_gguf_variant pair_id project_id archived created_at "
                     "updated_at forked_from_thread_id forked_from_message_id fork_boundary_message_id "
                     "fork_title_base settings_json modified_at"),
    "chat_messages": "id thread_id parent_id role content_json attachments_json metadata_json created_at",
    "chat_thread_summaries": "thread_id covered_digest covered_messages summary model manual created_at",
    "prompt_entries": "id name text created_at updated_at kind item_id",
    "prompt_lists": "id name items_json created_at updated_at",
    "chat_settings": "key value_json updated_at",
    "app_settings": "key value_json updated_at",
    "training_runs": ("id status model_name dataset_name config_json started_at ended_at total_steps final_step "
                      "final_loss output_dir duration_seconds loss_sparkline display_name resume_blocked "
                      "resumed_from_run_id gpu_peak_allocated_bytes gpu_peak_reserved_bytes host_peak_rss_bytes "
                      "host_peak_commit_bytes"),
    "training_metrics": "run_id step loss learning_rate grad_norm eval_loss epoch num_tokens elapsed_seconds rl_json",
}
CHAT = set("""pinnedChatIds inferenceParams inferenceParamsByModel rememberParamsPerModel customPresets
activePreset activePresetSource presetEditedKeys autoTitle reasoningEffort preserveThinking collapseHtmlArtifacts
searchImages autoHealToolCalls nudgeToolCalls deduplicateToolCalls maxToolCallsPerMessage toolCallTimeout
reasoningEnabled toolsEnabled codeToolsEnabled webFetchToolsEnabled deepResearchEnabled researchWebsitePolicy
researchModelTimeoutSeconds ragMode ragTopK ragAutoInject ragAutoInjectMinScore ragOcrScanned ragCaptionFigures
speculativeType gpuMemoryMode expandQuantizations showAllQuantizations fitOnDeviceOnly autoCompactEnabled
autoCompactPercent autoCompactPercentByModel keepRunningWhenTabClosed""".split())
APP = set("""client_preferences chat_background personalization onboarding model_picker_pinned
model_sampling_defaults openai_api_auto_switch_overrides include_current_date_in_prompt chat_show_model_disclaimer
systemone_enabled systemone_model systemone_device systemone_backend systemone_native_ctx multi_model_mode
keep_multiple_models_loaded model_memory_keep_resident tool_result_max_chars web_search_max_results
web_search_blocked_sites openai_api_auto_unload_idle_seconds first_token_timeout_minutes""".split())
OMIT = re.compile(r"password|secret|apikey|accesstoken|refreshtoken|authtoken|hftoken|hubtoken|bearer|"
                  r"authorization|credential|cookie|privatekey|customheaders|permissionmode|sandboxlevel|"
                  r"allowartifactnetworkaccess|confirmtoolcalls|trustremotecode|customllamacpppath|"
                  r"environmentvariables|^env$|^token$|^headers$|^extraargs$|^command$", re.I)


def permitted(table, key):
    if table == "chat_settings":
        return key in CHAT
    if table == "app_settings":
        return key in APP or bool(re.fullmatch(r"last_local_model_load(?::[a-f0-9]{32})?", key))
    return True


def clean(value):
    if isinstance(value, list):
        return [clean(item) for item in value]
    if isinstance(value, dict):
        return {k: clean(v) for k, v in value.items() if not OMIT.search(re.sub(r"[^a-zA-Z]", "", k))}
    return value


def state(folder):
    snapshot = {}
    for suffix in ("", "-wal", "-journal"):
        path = install.direct(folder / ("studio.db" + suffix))
        if path.is_file():
            st = path.stat()
            snapshot[path] = (st.st_size, st.st_mtime_ns, st.st_ino)
    if folder / "studio.db" not in snapshot:
        raise ValueError(f"Missing studio.db under {folder}")
    return snapshot


def read_tables(db):
    db.execute("PRAGMA trusted_schema=OFF")
    if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
        raise ValueError("Profile copy failed integrity check")
    present = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if not {"chat_threads", "chat_messages", "chat_settings", "app_settings"} <= present:
        raise ValueError("Incomplete NYX profile database")
    result = {}
    for table, spec in TABLES.items():
        if table not in present:
            continue
        available = {col[1] for col in db.execute(f"PRAGMA table_info({table})")}
        cols = [col for col in spec.split() if col in available]
        rows = []
        for record in db.execute(f"SELECT {','.join(cols)} FROM {table} ORDER BY rowid"):
            row = dict(zip(cols, record))
            if not permitted(table, row.get("key")):
                continue
            for col, value in row.items():
                if col.endswith("_json") and value:
                    row[col] = json.dumps(clean(json.loads(value)), ensure_ascii=False, separators=(",", ":"))
            rows.append(row)
        result[table] = rows
    return result


def summary(tables):
    return ", ".join(f"{key}={len(tables.get(key, []))}" for key in
                     ("chat_threads", "chat_messages", "chat_settings", "app_settings", "training_runs"))


def export(folder, work):
    print("NYX | Chat and settings source:", folder)
    before = state(folder)
    with tempfile.TemporaryDirectory(dir=work) as tmp:
        for source in before:
            shutil.copyfile(source, Path(tmp) / source.name)
        if state(folder) != before:
            raise ValueError("Profile changed. Close NYX before syncing.")
        with closing(sqlite3.connect(Path(tmp) / "studio.db")) as db:
            tables = read_tables(db)
    path = work / "profile.json"
    path.write_text(json.dumps({"version": 1, "tables": tables}, ensure_ascii=False,
                               sort_keys=True, separators=(",", ":"), allow_nan=False), encoding="utf8")
    print("NYX | Snapshot", summary(tables))
    return path


def already_imported(destination, checksum):
    install.direct(destination)
    if not destination.exists():
        if any(destination.with_name(destination.name + ext).exists() for ext in ("-wal", "-shm", "-journal")):
            raise ValueError("Orphan database sidecars found. Use a new data folder.")
        return False
    with closing(sqlite3.connect(destination.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        row = db.execute("SELECT value_json FROM app_settings WHERE key=?", (MARKER,)).fetchone()
    if not row or row[0] != json.dumps(checksum):
        raise ValueError("Existing NYX history preserved. Restore into a new data folder.")
    return True


def localize(tables, root):
    # Only translate known model/profile paths. Never rewrite messages or prompts.
    def translate(value):
        if isinstance(value, list):
            return [translate(x) for x in value]
        if isinstance(value, dict):
            return {translate(k): translate(v) for k, v in value.items()}
        if isinstance(value, str):
            path = value.replace(chr(92), "/")
            clean_path = path.casefold()
            for segment, dest in (("/outputs/", root / "data/nyx/outputs"),
                                  ("/assets/datasets/uploads/", root / "data/nyx/assets/datasets/uploads"),
                                  ("/decision/models/", root / "decision/models"),
                                  ("/decision/datasets/", root / "decision/datasets"),
                                  ("/models/", root / "models")):
                before, found, tail = clean_path.partition(segment)
                if found and before.endswith(("/nyx", "/data/studio", "/data/nyx", "/.unsloth/studio")):
                    suffix = path[len(before) + len(segment):]
                    if segment == "/models/" and (not suffix.casefold().endswith(".gguf")
                                                  or "/" in suffix or ":" in suffix):
                        return value
                    if not suffix:
                        return str(dest)
                    if not suffix.startswith("/") and ".." not in suffix and ":" not in suffix:
                        return str(dest / suffix)
        return value

    for table, rows in tables.items():
        for row in rows:
            if table == "chat_threads":
                row["model_id"] = translate(row.get("model_id"))
            if table == "training_runs":
                for column in ("model_name", "dataset_name", "output_dir"):
                    if column in row:
                        row[column] = translate(row[column])
            for key in ("settings_json", "config_json", "value_json"):
                if row.get(key):
                    obj = json.loads(row[key])
                    localized = translate(obj)
                    if obj != localized:
                        row[key] = json.dumps(localized, ensure_ascii=False, separators=(",", ":"))


def populate(db, tables, checksum, schema):
    if not {"chat_threads", "chat_messages", "chat_settings", "app_settings"} <= tables.keys():
        raise ValueError("Incomplete profile snapshot")
    db.execute("PRAGMA foreign_keys=ON")
    db.row_factory = sqlite3.Row
    schema(db)
    with db:
        for table, fields in TABLES.items():
            for row in tables.get(table, []):
                if not row or not row.keys() <= set(fields.split()) or not permitted(table, row.get("key")):
                    raise ValueError("Unexpected profile field in " + table)
                cols = [c for c in fields.split() if c in row]
                params = ",".join("?" for _ in cols)
                db.execute(f"INSERT INTO {table} ({','.join(cols)}) VALUES ({params})",
                           [row[k] for k in cols])
        db.execute("INSERT INTO app_settings (key,value_json,updated_at) VALUES (?,?,datetime('now'))",
                   (MARKER, json.dumps(checksum)))
    schema(db)
    db.row_factory = None
    if db.execute("PRAGMA foreign_key_check").fetchone() or db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
        raise ValueError("Restored profile integrity check failed")
    for table in ("chat_threads", "chat_messages", "training_runs"):
        if db.execute(f"SELECT count(*) FROM {table}").fetchone()[0] != len(tables.get(table, [])):
            raise ValueError("Restore count mismatch: " + table)
    db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    if db.execute("PRAGMA journal_mode=DELETE").fetchone()[0] != "delete":
        raise ValueError("Could not seal local database")


def import_snapshot(root, checksum):
    source = install.direct(root / KEY)
    destination = source.parent / "studio.db"
    if already_imported(destination, checksum):
        print("NYX | Profile already imported, keeping newer local messages.")
        return
    if install.sha(source).hex() != checksum:
        raise ValueError("Profile snapshot checksum changed")
    doc = json.loads(source.read_bytes())
    if doc["version"] != 1 or not doc["tables"].keys() <= TABLES.keys():
        raise ValueError("Unexpected profile format")
    localize(doc["tables"], root)
    # Run only in the built environment. Schema creation is from the local NYX code.
    from standalone import launch
    env = launch.environment(None, data_root=root)
    os.environ.clear()
    os.environ.update(env)
    sys.path.insert(0, str(launch.BACKEND))
    from storage.studio_db import _ensure_schema
    with tempfile.TemporaryDirectory(dir=destination.parent) as tmp:
        staged = Path(tmp) / "fresh.db"
        with closing(sqlite3.connect(staged)) as db:
            populate(db, doc["tables"], checksum, _ensure_schema)
        if not already_imported(destination, checksum):
            # Windows rename fails if another application created the target.
            staged.rename(destination)
    if already_imported(destination, checksum) and install.sha(source).hex() == checksum:
        source.unlink()  # Only this verified staging file, never the original database.
    print("NYX | Imported and verified", summary(doc["tables"]))


if __name__ == "__main__":
    import_snapshot(Path(sys.argv[1]), sys.argv[2])
