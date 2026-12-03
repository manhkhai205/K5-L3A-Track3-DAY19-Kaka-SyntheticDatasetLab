"""Shared data contracts, enums, system prompt, and config loader.

File dùng chung đã khóa cho cả @manhkhai205 và @ducanh005 để làm việc song song
không bị conflict. Chỉ sử dụng thư viện chuẩn của Python.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any


class TaskType(str, Enum):
    """Phân loại tác vụ SQL trong environment."""

    SELECT = "select"
    MUTATION = "mutation"


class FailReason(str, Enum):
    """Mã lý do FAIL chuẩn hóa dùng chung giữa verifier, generator và stats."""

    EMPTY_OUTPUT = "empty_output"
    NO_SQL_BLOCK = "no_sql_block"
    MULTIPLE_SQL_BLOCKS = "multiple_sql_blocks"
    SYNTAX_ERROR = "syntax_error"
    TIMEOUT = "timeout"
    READ_ONLY_VIOLATION = "read_only_violation"
    WRONG_RESULT_SNAPSHOT_A = "wrong_result_snapshot_a"
    WRONG_RESULT_SNAPSHOT_B = "wrong_result_snapshot_b"
    DB_DIFF_MISMATCH_A = "db_diff_mismatch_a"
    DB_DIFF_MISMATCH_B = "db_diff_mismatch_b"
    INVARIANT_VIOLATION = "invariant_violation"
    API_ERROR = "api_error"


SYSTEM_PROMPT_VI: str = (
    "Bạn là chuyên gia SQLite. Nhiệm vụ của bạn là đọc schema, dữ liệu mẫu "
    "và yêu cầu nghiệp vụ bằng tiếng Việt rồi viết câu lệnh SQL tương thích SQLite.\n"
    "Quy tắc bắt buộc:\n"
    "1. Chỉ trả về DUY NHẤT một khối mã SQL theo định dạng ```sql ... ```.\n"
    "2. Không viết nhiều phương án và không thêm khối ```sql thứ hai.\n"
    "3. Với bài cập nhật dữ liệu (UPDATE/DELETE/INSERT), có thể viết nhiều câu lệnh "
    "ngăn cách bằng dấu chấm phẩy `;` trong cùng một khối ```sql duy nhất.\n"
    "4. Chỉ dùng đúng tên bảng và tên cột trong schema đã cho."
)


@dataclass
class TaskSpec:
    """Đặc tả một task được sinh từ template và seed."""

    task_id: str
    template_id: str
    task_type: str
    seed_public: int
    seed_hidden: int
    prompt_vi: str
    reference_sql: str
    order_sensitive: bool = False
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        """Chuyển TaskSpec thành dict tuần tự hóa được ra JSON."""
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> TaskSpec:
        """Khởi tạo TaskSpec từ dict."""
        return cls(
            task_id=data["task_id"],
            template_id=data["template_id"],
            task_type=data["task_type"],
            seed_public=int(data["seed_public"]),
            seed_hidden=int(data["seed_hidden"]),
            prompt_vi=data["prompt_vi"],
            reference_sql=data["reference_sql"],
            order_sensitive=bool(data.get("order_sensitive", False)),
            metadata=dict(data.get("metadata", {})),
        )


@dataclass
class VerifyResult:
    """Kết quả chấm từ Verifier v1 hoặc v2."""

    passed: bool
    verifier_version: str
    extracted_sql: str | None = None
    fail_reason: str | None = None
    detail: str = ""
    passed_snapshot_a: bool = False
    passed_snapshot_b: bool = False

    def to_dict(self) -> dict[str, Any]:
        """Chuyển VerifyResult thành dict tuần tự hóa được ra JSON."""
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> VerifyResult:
        """Khởi tạo VerifyResult từ dict."""
        return cls(
            passed=bool(data["passed"]),
            verifier_version=data["verifier_version"],
            extracted_sql=data.get("extracted_sql"),
            fail_reason=data.get("fail_reason"),
            detail=data.get("detail", ""),
            passed_snapshot_a=bool(data.get("passed_snapshot_a", False)),
            passed_snapshot_b=bool(data.get("passed_snapshot_b", False)),
        )


@dataclass
class RolloutRecord:
    """Một lượt gọi model và kết quả chấm, lưu trong raw_rollouts.jsonl."""

    task_id: str
    template_id: str
    task_type: str
    seed_public: int
    seed_hidden: int
    rollout_idx: int
    model: str
    temperature: float
    prompt: str
    raw_output: str
    extracted_sql: str | None
    verdict: str
    fail_reason: str | None
    detail: str
    verifier_version: str
    latency_sec: float
    timestamp_utc: str

    def to_dict(self) -> dict[str, Any]:
        """Chuyển RolloutRecord thành dict tuần tự hóa được ra JSON."""
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> RolloutRecord:
        """Khởi tạo RolloutRecord từ dict."""
        return cls(
            task_id=data["task_id"],
            template_id=data["template_id"],
            task_type=data["task_type"],
            seed_public=int(data["seed_public"]),
            seed_hidden=int(data["seed_hidden"]),
            rollout_idx=int(data["rollout_idx"]),
            model=data["model"],
            temperature=float(data["temperature"]),
            prompt=data["prompt"],
            raw_output=data["raw_output"],
            extracted_sql=data.get("extracted_sql"),
            verdict=data["verdict"],
            fail_reason=data.get("fail_reason"),
            detail=data.get("detail", ""),
            verifier_version=data["verifier_version"],
            latency_sec=float(data["latency_sec"]),
            timestamp_utc=data["timestamp_utc"],
        )


@dataclass
class RedTeamCase:
    """Một ca thử lừa (exploit hoặc false-negative) dùng để kiểm định verifier."""

    case_id: str
    name: str
    task_id: str
    malicious_output: str
    expected_pass: bool
    note: str

    def to_dict(self) -> dict[str, Any]:
        """Chuyển RedTeamCase thành dict tuần tự hóa được ra JSON."""
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> RedTeamCase:
        """Khởi tạo RedTeamCase từ dict."""
        return cls(
            case_id=data["case_id"],
            name=data["name"],
            task_id=data["task_id"],
            malicious_output=data["malicious_output"],
            expected_pass=bool(data["expected_pass"]),
            note=data.get("note", ""),
        )


def load_config(path: str | Path = "configs/experiment.json") -> dict[str, Any]:
    """Đọc file cấu hình JSON trung tâm của bài lab."""
    config_path = Path(path)
    with config_path.open("r", encoding="utf-8") as f:
        return json.load(f)
