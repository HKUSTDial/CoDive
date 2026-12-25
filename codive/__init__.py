"""CoDive — A Full-Duplex, Self-Evolving Computer & Mobile Agent (HKUST(GZ) DIAL Lab)."""

from nano_skydive import __org__, __repo_url__, __version__
from nano_skydive.actor import DesktopActor, SafetyGuard
from nano_skydive.background import BackgroundWorkspace, WorkspaceRoutedActor, WorkspaceRoutedStreamer
from nano_skydive.brain import DemoBrain, GeminiLiveBrain, OpenAICompatBrain, OpenAIRealtimeBrain, ToolDispatcher
from nano_skydive.coords import CoordinateHarness, infer_coord_profile
from nano_skydive.frontier import (
    ActionTimeMachine,
    ContextBridge,
    RegionLens,
    SemanticRiskGuard,
    StructuralGrounder,
    UIControlNode,
)
from nano_skydive.main import build_parser, load_config, main
from nano_skydive.protocol import TOOL_SCHEMAS, AgentState, CollabMode, Config, MonitorRect, OverlayEvent
from nano_skydive.rsi import BackgroundSelfPlayEvolver, RSIEngine
from nano_skydive.temporal_codec import (
    SDP_FRAME_SCREEN_DELTA,
    SpeculativeResidualExecutor,
    TemporalFrameCodec,
    VisualDeltaFocuser,
)

__all__ = [
    "ActionTimeMachine",
    "AgentState",
    "BackgroundSelfPlayEvolver",
    "BackgroundWorkspace",
    "CollabMode",
    "Config",
    "ContextBridge",
    "CoordinateHarness",
    "DemoBrain",
    "DesktopActor",
    "GeminiLiveBrain",
    "MonitorRect",
    "OpenAICompatBrain",
    "OpenAIRealtimeBrain",
    "OverlayEvent",
    "RSIEngine",
    "RegionLens",
    "SDP_FRAME_SCREEN_DELTA",
    "SafetyGuard",
    "SemanticRiskGuard",
    "SpeculativeResidualExecutor",
    "StructuralGrounder",
    "TOOL_SCHEMAS",
    "TemporalFrameCodec",
    "ToolDispatcher",
    "UIControlNode",
    "VisualDeltaFocuser",
    "WorkspaceRoutedActor",
    "WorkspaceRoutedStreamer",
    "__org__",
    "__repo_url__",
    "__version__",
    "build_parser",
    "infer_coord_profile",
    "load_config",
    "main",
]
