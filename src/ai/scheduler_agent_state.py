"""Scheduler configuration state and domain operations for the AI agent."""

from __future__ import annotations

import hmac
from collections.abc import Callable
from typing import Unpack

from pydantic import ValidationError
from scheduler.config import (
    ClassPattern,
    CombinedConfig,
    CourseConfig,
    Day,
    FacultyConfig,
    LabConfig,
    Meeting,
    RoomConfig,
    TimeBlock,
    TimeRange,
)

from src.ai.agent_tool_types import (
    ConfigurationItem,
    ConfigurationItemCollection,
    ConfigurationItemType,
    JsonObject,
    ScheduleGenerator,
    ToolResult,
    ToolResultDetails,
)
from src.controllers.class_pattern_controller import ClassPatternController
from src.controllers.course_controller import CourseController
from src.controllers.faculty_controller import FacultyController
from src.controllers.lab_controller import LabController
from src.controllers.room_controller import RoomController
from src.controllers.schedule_generator_controller import schedule_generator_controller
from src.controllers.settings_controller import SettingsController
from src.controllers.time_block_controller import TimeBlockController
from src.models.configuration_model import (
    ConfigValidationError,
    ValidationProblem,
    create_draft_config,
    validate_config,
)
from src.views.configuration_editor import PANEL_COMBINATIONS

COMBINATIONS_PASSWORD = "HaTz"
WEEKDAYS = {"MON", "TUE", "WED", "THU", "FRI"}


def empty_scheduler_config() -> CombinedConfig:
    return create_draft_config()


class SchedulerAgentState:
    """Thin bridge between the AI and the scheduler configuration object."""

    def __init__(
        self,
        config: CombinedConfig | None = None,
        save_configuration: Callable[[str], None] | None = None,
        schedule_generator: ScheduleGenerator | None = None,
        confirm_action: Callable[[str], bool] | None = None,
    ):
        self.config = config if config is not None else empty_scheduler_config()
        self.has_active_configuration = config is not None
        self._save_configuration = save_configuration
        self._schedule_generator = schedule_generator or schedule_generator_controller
        self._confirm_action = confirm_action

    @staticmethod
    def _result(
        success: bool,
        message: str,
        **details: Unpack[ToolResultDetails],
    ) -> ToolResult:
        return {"success": success, "message": message, **details}

    @staticmethod
    def configuration_required_message() -> str:
        return "Please create or load a configuration in the Configuration Editor before working with scheduler configuration."

    def get_active_configuration_status(self) -> ToolResult:
        return self._result(
            self.has_active_configuration,
            "A scheduler configuration is active."
            if self.has_active_configuration
            else self.configuration_required_message(),
        )

    def list_combinations(self, password: str) -> ToolResult:
        if not hmac.compare_digest(password.encode(), COMBINATIONS_PASSWORD.encode()):
            return self._result(
                False,
                "The password is incorrect. Ask the user to try again; do not show "
                "or guess the combinations.",
            )
        combinations = [
            {"name": name, "panels": list(panels), "hat": hat}
            for name, panels, hat in PANEL_COMBINATIONS
        ]
        return self._result(
            True,
            "Available configuration combinations and their duck hats.",
            combinations=combinations,
        )

    def get_config_summary(self) -> ToolResult:
        config = self.config.config
        return self._result(
            True,
            "\n".join(
                f"{name}: {len(items)}"
                for name, items in (
                    ("Rooms", config.rooms),
                    ("Labs", config.labs),
                    ("Courses", config.courses),
                    ("Faculty", config.faculty),
                )
            ),
        )

    def inspect_configuration(self, area: str = "all") -> ToolResult:
        payload = self.config.model_dump(mode="json")
        slots = payload["time_slot_config"]
        classes = slots["classes"]
        areas = {name: payload["config"][name] for name in ("rooms", "labs", "courses", "faculty")}
        areas.update(
            class_patterns=classes,
            meetings=[
                {
                    "class_pattern_index": pattern_index,
                    "class_pattern_credits": pattern["credits"],
                    **meeting,
                }
                for pattern_index, pattern in enumerate(classes)
                for meeting in pattern["meetings"]
            ],
            time_blocks=slots["times"],
            global_settings={
                "limit": payload["limit"],
                "optimizer_flags": payload["optimizer_flags"],
                "max_time_gap": slots["max_time_gap"],
                "min_time_overlap": slots["min_time_overlap"],
            },
        )
        if area == "all":
            result = payload
        elif area in areas:
            result = areas[area]
        else:
            return self._result(False, f"Unknown configuration area '{area}'.")
        return self._result(True, f"Inspected configuration area '{area}'.", data=result)

    def create_configuration_item(
        self,
        *,
        area: str,
        item: JsonObject,
        item_key: str | None = None,
    ) -> ToolResult:
        try:
            if area in {"rooms", "labs", "courses", "faculty", "class_patterns"}:
                item = dict(item)
                defaults = {
                    "rooms": {"capacity": 1, "features": [], "times": None},
                    "labs": {"capacity": 1, "features": [], "times": None},
                    "courses": {
                        "credits": 3,
                        "capacity": 1,
                        "room": [],
                        "lab": [],
                        "conflicts": [],
                        "faculty": None,
                        "modality": "in_person",
                        "required_room_features": [],
                        "required_lab_features": [],
                        "reserve_room_during_lab": False,
                    },
                    "faculty": {
                        "maximum_credits": 12,
                        "maximum_days": 5,
                        "minimum_credits": 0,
                        "unique_course_limit": 3,
                        "times": {},
                        "course_preferences": {},
                        "room_preferences": {},
                        "lab_preferences": {},
                        "mandatory_days": [],
                    },
                    "class_patterns": {},
                }[area]
                for field, default in defaults.items():
                    item.setdefault(field, default)
                collection = self._item_collection(area)
                parsed = self._parse_item(area, item)
                key = self._item_identity(area, parsed)
                if message := self._duplicate_item(area, collection, parsed):
                    return self._result(False, message)
                self._apply_item_values(area, parsed)
            elif area == "meetings":
                pattern = self._find_pattern(item_key)
                parsed = Meeting.model_validate(item)
                if any(existing.day == parsed.day for existing in pattern.meetings):
                    return self._result(
                        False,
                        f"Pattern {item_key} already has a meeting on {parsed.day}.",
                    )
                pattern.meetings.append(parsed)
            elif area == "time_blocks":
                if not item_key:
                    return self._result(False, "A weekday item_key is required for time_blocks.")
                day = item_key.upper()
                if day not in WEEKDAYS:
                    return self._result(False, f"Unknown weekday '{item_key}'.")
                blocks = item.get("blocks")
                if not isinstance(blocks, list) or not blocks:
                    return self._result(False, "time_blocks item must include a 'blocks' list.")
                for block in (TimeBlock.model_validate(value) for value in blocks):
                    TimeBlockController.add_block(
                        self.config.time_slot_config.times,
                        day,
                        block.start,
                        block.spacing,
                        block.end,
                    )
            else:
                return self._result(
                    False, f"Items cannot be created in configuration area '{area}'."
                )
        except (ValidationError, TypeError, ValueError) as error:
            return self._result(False, f"Could not create {area} item: {error}")
        created_key = item_key or (key if "key" in locals() else "")
        return self._result(True, f"Created {area} item '{created_key}'.")

    def update_configuration_item(
        self,
        *,
        area: str,
        item_key: str | None,
        item: JsonObject,
    ) -> ToolResult:
        if not item_key:
            return self._result(False, "An item_key is required to update a configuration item.")
        try:
            if area == "time_blocks":
                day = item_key.upper()
                if day not in WEEKDAYS:
                    return self._result(False, f"Unknown weekday '{item_key}'.")
                if day not in self.config.time_slot_config.times:
                    return self._result(False, f"No time blocks found for {day}.")
                blocks = item.get("blocks")
                if not isinstance(blocks, list):
                    return self._result(False, "time_blocks item must include a 'blocks' list.")
                self.config.time_slot_config.times[day] = [
                    TimeBlock.model_validate(block) for block in blocks
                ]
            elif area == "meetings":
                pattern_key, day = self._meeting_key(item_key)
                pattern = self._find_pattern(pattern_key)
                index = self._meeting_index(pattern, day)
                if index is None:
                    return self._result(
                        False, f"No meeting found for pattern {pattern_key} on {day}."
                    )
                values = pattern.meetings[index].model_dump(mode="json")
                values.update(item)
                updated = Meeting.model_validate(values)
                if any(
                    position != index and meeting.day == updated.day
                    for position, meeting in enumerate(pattern.meetings)
                ):
                    return self._result(
                        False,
                        f"Pattern {pattern_key} already has a meeting on {updated.day}.",
                    )
                pattern.meetings[index] = updated
            elif area in {"rooms", "labs", "courses", "faculty", "class_patterns"}:
                collection = self._item_collection(area)
                index = self._find_item_index(area, collection, item_key)
                if isinstance(index, str):
                    return self._result(False, index)
                existing = collection[index]
                values = existing.model_dump(mode="json")
                values.update(item)
                parsed = self._parse_item(area, values)
                if message := self._duplicate_item(area, collection, parsed, index):
                    return self._result(False, message)
                self._apply_item_values(area, parsed, existing=existing)
            else:
                return self._result(
                    False, f"Items cannot be updated in configuration area '{area}'."
                )
        except (ValidationError, TypeError, ValueError) as error:
            return self._result(False, f"Could not update {area} item '{item_key}': {error}")
        return self._result(True, f"Updated {area} item '{item_key}'.")

    def delete_configuration_item(self, *, area: str, item_key: str) -> ToolResult:
        if area == "time_blocks":
            day = item_key.upper()
            if day not in WEEKDAYS:
                return self._result(False, f"Unknown weekday '{item_key}'.")
            if day not in self.config.time_slot_config.times:
                return self._result(False, f"No time blocks found for {day}.")
            del self.config.time_slot_config.times[day]
        elif area == "meetings":
            try:
                pattern_key, day = self._meeting_key(item_key)
                pattern = self._find_pattern(pattern_key)
            except ValueError as error:
                return self._result(False, str(error))
            index = self._meeting_index(pattern, day)
            if index is None:
                return self._result(False, f"No meeting found for pattern {pattern_key} on {day}.")
            if len(pattern.meetings) == 1:
                return self._result(
                    False,
                    "Cannot delete the only meeting in a class pattern; "
                    "delete the class pattern instead.",
                )
            del pattern.meetings[index]
        elif area in {"rooms", "labs", "courses", "faculty", "class_patterns"}:
            collection = self._item_collection(area)
            index = self._find_item_index(area, collection, item_key)
            if isinstance(index, str):
                return self._result(False, index)
            del collection[index]
        else:
            return self._result(False, f"Items cannot be deleted from configuration area '{area}'.")
        return self._result(True, f"Deleted {area} item '{item_key}'.")

    def _find_pattern(self, pattern_key: str | None) -> ClassPattern:
        if not pattern_key:
            raise ValueError("A class-pattern index is required.")
        try:
            index = int(pattern_key)
        except ValueError as error:
            raise ValueError("Class-pattern key must be its zero-based index.") from error
        if not 0 <= index < len(self.config.time_slot_config.classes):
            raise ValueError(f"No class pattern found at index {index}.")
        return self.config.time_slot_config.classes[index]

    @staticmethod
    def _meeting_key(item_key: str) -> tuple[str, str]:
        if "::" not in item_key:
            raise ValueError("Meeting item_key must be CLASS_PATTERN_INDEX::DAY.")
        pattern_key, day = item_key.rsplit("::", 1)
        return pattern_key, day.upper()

    @staticmethod
    def _meeting_index(pattern: ClassPattern, day: str) -> int | None:
        return next((i for i, meeting in enumerate(pattern.meetings) if meeting.day == day), None)

    def update_configuration_settings(
        self,
        *,
        limit: int | None = None,
        optimizer_flags: list[str] | None = None,
        max_time_gap: int | None = None,
        min_time_overlap: int | None = None,
    ) -> ToolResult:
        if limit is not None and limit <= 0:
            return self._result(False, "limit must be a positive integer.")
        if max_time_gap is not None and max_time_gap < 0:
            return self._result(False, "max_time_gap cannot be negative.")
        if min_time_overlap is not None and min_time_overlap < 0:
            return self._result(False, "min_time_overlap cannot be negative.")
        changed: list[str] = []
        if limit is not None or optimizer_flags is not None:
            try:
                SettingsController.update_settings(
                    self.config,
                    self.config.limit if limit is None else limit,
                    self.config.optimizer_flags if optimizer_flags is None else optimizer_flags,
                )
            except (TypeError, ValueError) as error:
                return self._result(False, f"Could not update global settings: {error}")
            if limit is not None:
                changed.append("limit")
            if optimizer_flags is not None:
                changed.append("optimizer_flags")
        for name, value in (
            ("max_time_gap", max_time_gap),
            ("min_time_overlap", min_time_overlap),
        ):
            if value is not None:
                object.__setattr__(self.config.time_slot_config, name, value)
                changed.append(name)
        if not changed:
            return self._result(False, "No settings were provided to update.")
        return self._result(True, f"Updated global settings: {', '.join(changed)}.")

    def validate_current_config(self) -> ToolResult:
        problems = validate_config(self.config)
        if not problems:
            return self._result(True, "The current configuration is valid.")
        lines = [
            f"Validation issues ({len(problems)}):",
            *(
                f"- {problem.area}: {problem.item or 'overall configuration'} -> {problem.message}"
                for problem in problems
            ),
        ]
        return self._result(
            False,
            "\n".join(lines),
            errors=self._validation_errors(problems),
        )

    @staticmethod
    def _validation_errors(
        problems: list[ValidationProblem],
    ) -> list[dict[str, str | None]]:
        return [
            {"area": problem.area, "item": problem.item, "message": problem.message}
            for problem in problems
        ]

    def save_current_config(self, config_name: str) -> ToolResult:
        if self._save_configuration is None:
            return self._result(
                False,
                "Configuration downloads are only available through the Configuration Editor.",
            )
        try:
            self._save_configuration(config_name)
        except (ConfigValidationError, OSError, ValueError) as error:
            if isinstance(error, ConfigValidationError):
                return self._result(
                    False,
                    "Configuration was not saved because validation failed.",
                    errors=self._validation_errors(error.problems),
                )
            return self._result(False, f"Could not save configuration '{config_name}': {error}")
        return self._result(
            True,
            f"Configuration save completed for '{config_name}.json'.",
            action="saved",
            save_destination="download",
        )

    def generate_schedules(self) -> ToolResult:
        problems = validate_config(self.config)
        if problems:
            return self._result(
                False,
                "Cannot generate schedules until the configuration is valid.",
                errors=self._validation_errors(problems),
            )
        state, error = self._schedule_generator.generate_active_configuration(self.config)
        if error:
            return self._result(False, f"Schedule generation failed: {error}")
        if state is None or state.generated == 0:
            return self._result(False, "No valid schedules could be generated.")
        return self._result(
            True,
            f"Schedule generation complete. Generated {state.generated} schedule(s), "
            f"{state.valid} valid. View generated schedules in the Schedule Viewer tab.",
            action="generated",
            generated=state.generated,
            valid=state.valid,
        )

    def _item_collection(self, area: str) -> ConfigurationItemCollection:
        if area == "class_patterns":
            return self.config.time_slot_config.classes
        if area not in {"rooms", "labs", "courses", "faculty"}:
            raise ValueError(f"Unknown configuration area '{area}'.")
        return getattr(self.config.config, area)

    @staticmethod
    def _parse_item(area: str, item: JsonObject) -> ConfigurationItem:
        try:
            return {
                "rooms": RoomConfig,
                "labs": LabConfig,
                "courses": CourseConfig,
                "faculty": FacultyConfig,
                "class_patterns": ClassPattern,
            }[area].model_validate(item)
        except KeyError as error:
            raise ValueError(f"Unknown configuration area '{area}'.") from error

    @staticmethod
    def _require_item_type(
        item: ConfigurationItem,
        model: type[ConfigurationItemType],
    ) -> ConfigurationItemType:
        if not isinstance(item, model):
            raise TypeError(f"Expected {model.__name__}, got {type(item).__name__}.")
        return item

    @classmethod
    def _same_item_identity(
        cls,
        area: str,
        first: ConfigurationItem,
        second: ConfigurationItem,
    ) -> bool:
        if area == "courses":
            first = cls._require_item_type(first, CourseConfig)
            second = cls._require_item_type(second, CourseConfig)
            return (
                first.course_id.casefold() == second.course_id.casefold()
                and first.section_id == second.section_id
            )
        return (
            cls._item_identity(area, first).casefold()
            == cls._item_identity(area, second).casefold()
        )

    def _duplicate_item(
        self,
        area: str,
        collection: ConfigurationItemCollection,
        item: ConfigurationItem,
        exclude: int = -1,
    ) -> str | None:
        if area == "class_patterns" or not any(
            index != exclude and self._same_item_identity(area, current, item)
            for index, current in enumerate(collection)
        ):
            return None
        return (
            f"A {area.rstrip('s')} item with key "
            f"'{self._item_identity(area, item)}' already exists."
        )

    @staticmethod
    def _availability_values(
        times: dict[Day, list[TimeRange]] | None,
    ) -> dict[str, list[str]] | None:
        if times is None:
            return None
        return {
            day: [f"{item.start}-{item.end}" for item in ranges] for day, ranges in times.items()
        }

    def _apply_item_values(
        self,
        area: str,
        item: ConfigurationItem,
        *,
        existing: ConfigurationItem | None = None,
    ) -> None:
        operations = {
            "rooms": (
                RoomConfig,
                RoomController,
                self.config.config.rooms,
                "add_room",
                "update_room",
                ("name", "capacity", "features", "times"),
            ),
            "labs": (
                LabConfig,
                LabController,
                self.config.config.labs,
                "add_lab",
                "update_lab",
                ("name", "capacity", "features", "times"),
            ),
            "faculty": (
                FacultyConfig,
                FacultyController,
                self.config.config.faculty,
                "add_member",
                "update_member",
                (
                    "name",
                    "maximum_credits",
                    "minimum_credits",
                    "unique_course_limit",
                    "times",
                    "maximum_days",
                    "course_preferences",
                    "room_preferences",
                    "lab_preferences",
                    "mandatory_days",
                ),
            ),
            "courses": (
                CourseConfig,
                CourseController,
                self.config.config.courses,
                "add_course",
                "update_course",
                (
                    "course_id",
                    "section_id",
                    "credits",
                    "capacity",
                    "modality",
                    "room",
                    "lab",
                    "required_room_features",
                    "required_lab_features",
                    "reserve_room_during_lab",
                    "conflicts",
                    "faculty",
                ),
            ),
            "class_patterns": (
                ClassPattern,
                ClassPatternController,
                self.config.time_slot_config.classes,
                "add_pattern",
                "update_pattern",
                ("credits", "meetings", "disabled", "start_time"),
            ),
        }
        try:
            model, controller, collection, add, update, fields = operations[area]
        except KeyError as error:
            raise ValueError(f"Unknown configuration area '{area}'.") from error
        item = self._require_item_type(item, model)
        is_update = existing is not None
        current = self._require_item_type(existing, model) if is_update else None
        availability = (
            self._availability_values(self._require_item_type(item, RoomConfig).times)
            if area == "rooms"
            else None
        )
        values = tuple(
            availability if area == "rooms" and field == "times" else getattr(item, field)
            for field in fields
        )
        method = getattr(controller, update if is_update else add)
        method(collection, current, *values) if is_update else method(collection, *values)

    @classmethod
    def _item_identity(cls, area: str, item: ConfigurationItem) -> str:
        if area == "courses":
            item = cls._require_item_type(item, CourseConfig)
            return f"{item.course_id}::{item.section_id or 'default'}"
        if area == "class_patterns":
            item = cls._require_item_type(item, ClassPattern)
            return str(item.credits)
        model = {"rooms": RoomConfig, "labs": LabConfig, "faculty": FacultyConfig}.get(area)
        if model is None:
            raise ValueError(f"Unknown configuration area '{area}'.")
        item = cls._require_item_type(item, model)
        return item.name

    def _find_item_index(
        self,
        area: str,
        collection: ConfigurationItemCollection,
        item_key: str,
    ) -> int | str:
        if area == "class_patterns":
            try:
                index = int(item_key)
            except ValueError:
                return "Class-pattern item_key must be its zero-based index."
            if not 0 <= index < len(collection):
                return f"No class pattern found at index {index}."
            return index
        if area == "courses":
            course_id, section = item_key.split("::", 1) if "::" in item_key else (item_key, None)
            matches = [
                index
                for index, course in enumerate(collection)
                if isinstance(course, CourseConfig)
                and course.course_id.casefold() == course_id.casefold()
                and (section is None or (course.section_id or "default") == section)
            ]
            if len(matches) > 1:
                keys = [self._item_identity(area, collection[index]) for index in matches]
                return f"'{item_key}' is ambiguous. Use one of: {', '.join(keys)}."
            if not matches:
                return f"No course found with key '{item_key}'."
            return matches[0]
        for index, item in enumerate(collection):
            if self._item_identity(area, item).casefold() == item_key.casefold():
                return index
        return f"No {area.rstrip('s')} item found with key '{item_key}'."
