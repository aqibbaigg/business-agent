"""run_full_pipeline.STEPS is the single list of steps; the health check must know every table they write."""
from conftest import ROOT, load_module

pipeline = load_module("run_full_pipeline.py", "pipeline_under_test")
health = load_module("scripts/check_database.py", "check_database_under_test")


def test_every_step_script_exists():
    for folder, script, *_ in pipeline.STEPS:
        assert (ROOT / folder / script).exists(), f"{folder}/{script}"


def test_every_result_table_is_health_checked():
    written = {t for *_, writes in pipeline.STEPS for t in writes}
    assert written <= set(health.ANALYTICS_TABLES), sorted(written - set(health.ANALYTICS_TABLES))


def test_every_switch_names_a_step_and_a_setting():
    from settings import SETTINGS
    steps = {f"{folder}/{script}" for folder, script, *_ in pipeline.STEPS}
    for step, key in pipeline.SWITCHES.items():
        assert step in steps, step
        assert key in SETTINGS["pipeline"], key
        assert pipeline.switched_off(step) == (not SETTINGS["pipeline"][key])
    assert not pipeline.switched_off("scripts/validate_data_sync.py")     # only listed steps can be switched off


def test_validation_runs_last():
    assert pipeline.STEPS[-1][1] == "validate_data_sync.py"


def test_every_warehouse_table_is_in_the_schema():
    from db import WAREHOUSE_TABLES
    schema = (ROOT / "sql" / "schema.sql").read_text(encoding="utf-8")
    for t in WAREHOUSE_TABLES:
        assert f"CREATE TABLE {t} (" in schema, t
