from __future__ import annotations

from pathlib import Path
from typing import Annotated, List, Literal, Optional
from pydantic import BaseModel, Field, field_validator


class StoredModel(BaseModel):
    """保留旧版本及扩展工具写入的字段。"""
    model_config = {"extra": "allow"}


class ChromaParams(StoredModel):
    """多色幕布色度解混 + 联合包围盒归一化 + 高清 VP9 转码参数"""

    sample_mode: Literal["first_frame", "dynamic"] = "first_frame"
    offset_x_px: int = Field(default=0, ge=-1200, le=1200)
    auto_sample_bg: bool = True
    key_color: str = "#00FF00"
    despill_strength: float = Field(default=0.70, ge=0.0, le=1.0)
    protect_interior_color: bool = False
    interior_hole_min_area: int = Field(default=800, ge=0)
    scale_factor: float = Field(default=1.0, ge=0.3, le=2.5)
    crossfade_duration: float = Field(default=0.25, ge=0.08, le=1.0)
    choke: float = Field(default=0.06, ge=0.01, le=0.20)
    smooth_strength: float = Field(default=0.65, ge=0.0, le=0.90)
    fill_ratio: float = Field(default=0.0, ge=0.0, le=0.98)
    bottom_offset_px: int = Field(default=47, ge=-200, le=300)
    canvas_size: int = Field(default=600, ge=128, le=1200)
    fps: int = Field(default=24, ge=10, le=60)
    crf: int = Field(default=24, ge=15, le=45)
    trim_ratio: float = Field(default=0.24, ge=0.0, le=0.60)
    loop_mode: Literal["none", "pingpong", "crossfade", "auto_seamless"] = "none"
    trim_start: float = Field(default=0.0, ge=0.0, le=120.0)
    trim_end: float = Field(default=0.0, ge=0.0, le=120.0)
    hitmask_size: int = Field(default=256, ge=64, le=600)
    hitmask_threshold: int = Field(default=32, ge=1, le=254)


class ActiveSlot(StoredModel):
    """当前激活的下载监听槽位"""

    skin_id: str = "deepseek_whale"
    pose_id: str = "idle_calm"
    mode: Literal["step1", "step2"] = "step1"


class WorkbenchConfig(StoredModel):
    """全局工作台配置，持久化于 data/workbench_config.json"""

    watch_dir: str
    workspace_dir: str = "./workspace"
    mochidesk_dir: str = str(Path(__file__).resolve().parents[2] / "MochiDesk")
    ffmpeg_path: str = "ffmpeg"
    watcher_enabled: bool = True
    archive_policy: Literal["legacy", "fingerprint", "keep"] = "fingerprint"
    auto_prefix_pose_tag: bool = True
    auto_transcode_on_video: bool = True
    mute_sound: bool = False
    active_slot: ActiveSlot = Field(default_factory=ActiveSlot)
    default_chroma: ChromaParams = Field(default_factory=ChromaParams)


class ConfigPatch(BaseModel):
    model_config = {"extra": "forbid"}
    watch_dir: Optional[str] = None
    workspace_dir: Optional[str] = None
    mochidesk_dir: Optional[str] = None
    ffmpeg_path: Optional[str] = None
    archive_policy: Optional[Literal["legacy", "fingerprint", "keep"]] = None
    auto_prefix_pose_tag: Optional[bool] = None
    auto_transcode_on_video: Optional[bool] = None
    mute_sound: Optional[bool] = None
    default_chroma: Optional[ChromaParams] = None


Anchor = Literal["center", "left_edge", "right_edge", "bottom_edge"]


class MenuFields(BaseModel):
    anchor: Anchor = "center"
    menuVisible: bool = True
    slots: List[str] = Field(default_factory=list)


class Genes(StoredModel):
    backdrop: str = Field(default="#00FF00", pattern=r"^#[0-9a-fA-F]{6}$")
    appearance: str = ""
    anatomy: str = ""
    props: str = ""


class PoseTask(MenuFields):
    """单个角色动作槽位"""
    model_config = {"extra": "allow"}

    pose_id: str
    title: str
    category: Literal["L1 公共基础", "L2 角色招牌", "L3 隐藏彩蛋"] = "L1 公共基础"
    description: str = ""
    step1_prompt: str = ""
    step2_prompt: str = ""
    layout_mode: Literal["legacy", "anchor"] = "legacy"
    composition: str = ""
    motion: str = ""
    step1_locked: bool = False
    step2_locked: bool = False
    image_confirmed: bool = False
    video_confirmed: bool = False
    selected_image: Optional[str] = None
    selected_video: Optional[str] = None
    chroma_override: Optional[ChromaParams] = None
    loop: bool = True
    tags: List[str] = Field(default_factory=list)
    published_at: Optional[str] = None


class SkinTaskFile(BaseModel):
    """单个角色皮肤的任务队列文件，持久化于 data/tasks_<skin_id>.json"""

    skin_id: str
    name: str
    description: str = ""
    model_config = {"extra": "allow"}
    genes: Genes = Field(default_factory=Genes)
    draft_globals: dict = Field(default_factory=dict)
    reference_ghost_path: Optional[str] = None
    poses: List[PoseTask] = Field(default_factory=list)


class CreateSkinRequest(BaseModel):
    package: Literal["blank", "minimal", "full"] = "blank"
    skin_id: str
    name: str
    description: str = ""


class CreatePoseRequest(MenuFields):
    pose_id: str
    title: str
    category: Literal["L1 公共基础", "L2 角色招牌", "L3 隐藏彩蛋"] = "L1 公共基础"
    description: str = ""
    step1_prompt: str = ""
    step2_prompt: str = ""
    loop: bool = True
    tags: List[str] = Field(default_factory=list)


class ZoneDraft(BaseModel):
    source: str
    zones: dict[Literal["head", "belly", "tail", "special"], Optional[list[Annotated[float, Field(strict=True)]]]]

    @field_validator("zones")
    @classmethod
    def valid_rectangles(cls, zones):
        for rect in zones.values():
            if rect is not None and not (len(rect) == 4 and 0 <= rect[0] < rect[2] <= 1
                                         and 0 <= rect[1] < rect[3] <= 1):
                raise ValueError("热区必须位于完整画布内且宽高为正")
        return zones


class UpdatePoseRequest(BaseModel):
    zone_draft: Optional[ZoneDraft] = None
    layout_mode: Optional[Literal["legacy", "anchor"]] = None
    anchor: Optional[Anchor] = None
    menuVisible: Optional[bool] = None
    slots: Optional[dict[str, bool]] = None
    title: Optional[str] = None
    category: Optional[Literal["L1 公共基础", "L2 角色招牌", "L3 隐藏彩蛋"]] = None
    description: Optional[str] = None
    step1_prompt: Optional[str] = None
    step2_prompt: Optional[str] = None
    selected_image: Optional[str] = None
    selected_video: Optional[str] = None
    chroma_override: Optional[ChromaParams] = None
    composition: Optional[str] = None
    motion: Optional[str] = None
    step1_locked: Optional[bool] = None
    step2_locked: Optional[bool] = None
    image_confirmed: Optional[bool] = None
    video_confirmed: Optional[bool] = None
    clear_chroma_override: bool = False
    loop: Optional[bool] = None
    tags: Optional[List[str]] = None


class TranscodeRequest(BaseModel):
    zone_draft: Optional[ZoneDraft] = None
    layout_mode: Optional[Literal["legacy", "anchor"]] = None
    client: Optional[str] = None
    video_filename: Optional[str] = None
    params: Optional[ChromaParams] = None
    save_as_override: bool = True
    save_as_default: bool = False


class PublishRequest(BaseModel):
    loop: Optional[bool] = None
    tags: Optional[List[str]] = None


class GlobalPatch(BaseModel):
    zones: Optional[dict] = None

    @field_validator("zones")
    @classmethod
    def valid_zones(cls, value):
        return ZoneDraft(source="", zones=value).zones if value is not None else None

    model_config = {"extra": "forbid"}
    name: Optional[str] = Field(default=None, min_length=1)
    defaultPose: Optional[str] = None
    systemPrompt: Optional[str] = None
    accentColor: Optional[str] = Field(default=None, pattern=r"^#[0-9a-fA-F]{6}$")
    badgeIcon: Optional[str] = None
    cursor: Optional[str] = None
    particlePreset: Optional[str] = None
