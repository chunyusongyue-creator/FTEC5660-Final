import pytest
from src.tools.disclosure_tools import DisclosureTools


def test_disclosure_comparison(tmp_path):
    tools = DisclosureTools(tmp_path / "test.db")
    engine = tools.engine

    with engine.db:
        engine.db.executemany(
            "INSERT INTO filings VALUES(?,?,?,?,?,?,?)",
            [
                ("old", "TEST", 2023, "annual",
                 "2024-04-01", "synthetic_old.pdf", "old"),
                ("new", "TEST", 2023, "correction",
                 "2024-06-01", "synthetic_new.pdf", "new")
            ]
        )

        engine.db.executemany(
            "INSERT INTO chunks VALUES(?,?,?,?)",
            [
                ("old:1:0", "old", 1, "Cash: 100"),
                ("new:1:0", "new", 1, "Cash: 40")
            ]
        )

    engine.add_fact(
        "old", "old:1:0", "cash",
        2023, "consolidated", 100, "CNY"
    )

    engine.add_fact(
        "new", "new:1:0", "cash",
        2023, "consolidated", 40, "CNY"
    )

    result = tools.compare_versions(
        "old", "new", "2024-06-01"
    )

    assert result["compared_facts"] == 1
    assert result["changed_facts"] == 1
    assert result["changes"][0]["difference"] == -60
    assert result["changes"][0]["change_percent"] == -60
    assert result["changes"][0]["status"] == "REVIEW_REQUIRED"

    with pytest.raises(ValueError):
        tools.compare_versions(
            "old", "new", "2024-05-31"
        )

    engine.db.close()
