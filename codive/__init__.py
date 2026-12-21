"""CoDive — A Full-Duplex Computer & Mobile Agent That Works With You."""

from nano_skydive.actor import DesktopActor, SafetyGuard
from nano_skydive.background import BackgroundWorkspace, WorkspaceRoutedActor, WorkspaceRoutedStreamer
from nano_skydive.brain import DemoBrain, GeminiLiveBrain, OpenAICompatBrain, OpenAIRealtimeBrain, ToolDispatcher
from nano_skydive.coords import CoordinateHarness, infer_coord_profile
from nano_skydive.main import build_parser, load_config, main
from nano_skydive.protocol import TOOL_SCHEMAS, AgentState, CollabMode, Config, MonitorRect, OverlayEvent
from nano_skydive.rsi import BackgroundSelfPlayEvolver, RSIEngine

__version__ = "0.3.0"

__all__ = [
    "AgentState",
    "BackgroundSelfPlayEvolver",
    "BackgroundWorkspace",
    "CollabMode",
    "Config",
    "CoordinateHarness",
    "DemoBrain",
    "DesktopActor",
    "GeminiLiveBrain",
    "MonitorRect",
    "OpenAICompatBrain",
    "OpenAIRealtimeBrain",
    "OverlayEvent",
    "RSIEngine",
    "SafetyGuard",
    "TOOL_SCHEMAS",
    "ToolDispatcher",
    "WorkspaceRoutedActor",
    "WorkspaceRoutedStreamer",
    "__version__",
    "build_parser",
    "infer_coord_profile",
    "load_config",
    "main",
]
