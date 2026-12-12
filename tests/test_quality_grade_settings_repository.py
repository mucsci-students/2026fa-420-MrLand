from src.models.quality_grade_settings_repository import (
    load_quality_grade_settings,
    save_quality_grade_settings,
)
from src.models.quality_grading import QualityGradeSettings


def test_quality_grade_settings_repository_returns_defaults_and_copies_values(monkeypatch):
    import src.models.quality_grade_settings_repository as repository

    monkeypatch.setattr(repository, "_settings", QualityGradeSettings())
    assert load_quality_grade_settings().model_dump() == QualityGradeSettings().model_dump()

    settings = QualityGradeSettings(max_faculty_gap_minutes=45)
    save_quality_grade_settings(settings)
    settings.max_faculty_gap_minutes = 90

    loaded = load_quality_grade_settings()
    assert loaded.max_faculty_gap_minutes == 45

    loaded.max_faculty_gap_minutes = 10
    assert load_quality_grade_settings().max_faculty_gap_minutes == 45
