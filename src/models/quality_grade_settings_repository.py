"""Store the application's shared schedule quality grading settings."""

from src.models.quality_grading import QualityGradeSettings

_settings = QualityGradeSettings()


def load_quality_grade_settings() -> QualityGradeSettings:
    """Return a copy of the app-wide settings."""
    return _settings.model_copy(deep=True)


def save_quality_grade_settings(settings: QualityGradeSettings) -> None:
    """Replace the app-wide settings without retaining caller-owned state."""
    global _settings
    _settings = settings.model_copy(deep=True)
