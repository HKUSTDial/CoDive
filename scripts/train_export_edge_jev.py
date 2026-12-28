"""Train, RLCD-Calibrate, and Export CoDive's Bundled INT8 System-1 Decision Model (`EdgeJevGuiNet`).

Trains a compact 2-layer Residual MLP Cross-Encoder (`72 -> 96 -> 48 -> 1 + Skip`) under Strictly Proper
Scoring Rules (Log-Loss + Brier Score Calibration + Temperature Scaling) across 7 bilingual GUI CUA
decision tasks (`Q_action`, `Q_control`, `Q_skill`, `Q_utterance`, `Q_mode`, `Q_risk`, `Q_compose`, `Q_complete`),
then exports:
  1. `nano_skydive/assets/edge_jev_gui_int8.onnx` (PyTorch-free ONNX Runtime QInt8 graph)
  2. `nano_skydive/assets/edge_jev_gui_int8.meta.json` (RLCD temperature parameters & validation report)
  3. `nano_skydive/assets/edge_jev_gui_int8.npz` (Exact INT8 weight matrices + scales for zero-ORT Lite NumPy)
"""

from __future__ import annotations

import json
import math
import random
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

import numpy as np
import onnx
import onnxruntime as ort
import torch
import torch.nn as nn
import torch.nn.functional as F
from onnxruntime.quantization import QuantType, quantize_dynamic

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from nano_skydive.edge_jev import (  # noqa: E402
    ACTION_CRITERIA_DESCRIPTIONS,
    FEATURE_DIM,
    CalibratedGuiCrossScorerBackend,
    EdgeJevClient,
    OnnxEdgeJevBackend,
    encode_question_batch,
)


class EdgeJevGuiNet(nn.Module):
    """Compact System-1 Cross-Encoder Head (`72 -> 96 -> 48 -> 1` + Residual Linear Skip)."""

    def __init__(self, in_dim: int = FEATURE_DIM) -> None:
        super().__init__()
        self.fc1 = nn.Linear(in_dim, 96)
        self.fc2 = nn.Linear(96, 48)
        self.fc3 = nn.Linear(48, 1)
        self.skip = nn.Linear(in_dim, 1, bias=False)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        h1 = F.relu(self.fc1(x))
        h2 = F.relu(self.fc2(h1))
        return (self.fc3(h2) + self.skip(x)).squeeze(-1)


# ---------------------------------------------------------------------------
# Comprehensive Bilingual GUI CUA Decision Dataset Generator
# ---------------------------------------------------------------------------

def _make_slides_controls() -> tuple[dict[str, str], dict[str, dict[str, Any]]]:
    specs = [
        ("c0", "button", "button", "+ 新建幻灯片 (Ctrl+M) | newBtn", 210.0, 34.0, 140.0, 36.0, False),
        ("c1", "input", "textbox", "点击此处输入幻灯片标题… | stitle", 680.0, 195.0, 720.0, 62.0, True),
        ("c2", "textarea", "textbox", "点击此处输入正文要点（换行分条）… | sbody", 680.0, 490.0, 720.0, 390.0, True),
        ("c3", "div", "tab", "1. 未命名幻灯片", 110.0, 110.0, 180.0, 42.0, False),
    ]
    return _pack_controls(specs)


def _make_web_portal_controls(extra_distractors: int = 18) -> tuple[dict[str, str], dict[str, dict[str, Any]]]:
    specs: list[tuple[str, str, str, str, float, float, float, float, bool]] = [
        ("c0", "input", "searchbox", "搜索网页，或下达指令由 Dive 自动操作… | q", 440.0, 495.0, 480.0, 48.0, True),
        ("c1", "button", "button", "前往 | submit", 735.0, 495.0, 96.0, 48.0, False),
        ("c2", "a", "link", "Bing", 390.0, 575.0, 84.0, 38.0, False),
        ("c3", "a", "link", "Bilibili", 500.0, 575.0, 96.0, 38.0, False),
        ("c4", "a", "link", "GitHub", 615.0, 575.0, 90.0, 38.0, False),
        ("c5", "button", "button", "导出为 PDF | Export PDF", 880.0, 62.0, 110.0, 34.0, False),
        ("c6", "button", "button", "设置 | Settings", 955.0, 62.0, 64.0, 34.0, False),
        ("c7", "button", "button", "关闭弹窗 | ✕", 820.0, 180.0, 32.0, 32.0, False),
    ]
    nav_words = [
        "新闻 News", "地图 Maps", "视频 Videos", "学术 Academic", "图片 Images", "词典 Dict",
        "翻译 Translate", "天气 Weather", "财经 Finance", "体育 Sports", "科技 Tech", "帮助 Help",
        "反馈 Feedback", "隐私 Privacy", "条款 Terms", "历史 History", "收藏 Bookmarks", "消息 Inbox",
    ]
    for i in range(min(extra_distractors, len(nav_words))):
        cid = f"c{len(specs)}"
        specs.append((cid, "a", "link", nav_words[i], 80.0 + (i % 9) * 95.0, 110.0 + (i // 9) * 35.0, 78.0, 28.0, False))
    return _pack_controls(specs)


def _make_calc_controls() -> tuple[dict[str, str], dict[str, dict[str, Any]]]:
    specs: list[tuple[str, str, str, str, float, float, float, float, bool]] = [
        ("c0", "input", "textbox", "0 | disp", 500.0, 280.0, 320.0, 68.0, True),
        ("c1", "button", "button", "C", 380.0, 370.0, 70.0, 58.0, False),
        ("c2", "button", "button", "=", 620.0, 610.0, 70.0, 58.0, False),
        ("c3", "button", "button", "+", 620.0, 550.0, 70.0, 58.0, False),
        ("c4", "button", "button", "7", 380.0, 430.0, 70.0, 58.0, False),
        ("c5", "button", "button", "8", 460.0, 430.0, 70.0, 58.0, False),
    ]
    return _pack_controls(specs)


def _pack_controls(specs: list[tuple[str, str, str, str, float, float, float, float, bool]]) -> tuple[dict[str, str], dict[str, dict[str, Any]]]:
    ed_cnt = sum(1 for s in specs if s[8])
    crit: dict[str, str] = {}
    meta: dict[str, dict[str, Any]] = {}
    for cid, tag, role, lbl, cx, cy, w, h, is_ed in specs:
        crit[cid] = f"[{role} | {'editable' if is_ed else 'clickable'}] {lbl}"
        meta[cid] = {
            "tag": tag,
            "role": role,
            "label": lbl,
            "cx": cx,
            "cy": cy,
            "width": w,
            "height": h,
            "is_editable": is_ed,
            "is_sole_editable": bool(is_ed and ed_cnt == 1),
            "filled_count": 0,
            "failed_count": 0,
        }
    return crit, meta


def build_dataset(seed: int = 42) -> list[dict[str, Any]]:
    rng = random.Random(seed)
    samples: list[dict[str, Any]] = []

    # 1. Q_action samples (all 12 primitives, bilingual variants)
    action_templates: list[tuple[str, str, str, int, bool, bool]] = [
        ("打开网页 https://github.com/HKUSTDial/CoDive", "studio:home", "open_url", 1, True, True),
        ("用必应搜索 EdgeJev 离线智能体", "studio:home", "open_url", 1, True, True),
        ("Search for non-autoregressive decision models on Bing", "studio:home", "open_url", 1, True, True),
        ("打开浏览器搜一下 GTA6 预告片", "desktop:default", "open_url", 1, False, False),
        ("打开幻灯片", "studio:home", "launch_app", 1, True, True),
        ("启动记事本", "studio:home", "launch_app", 1, True, True),
        ("Launch calculator app", "desktop:default", "launch_app", 1, False, False),
        ("打开画板工具", "studio:home", "launch_app", 1, True, True),
        ("把微信窗口最小化", "desktop:default", "window_control", 1, True, False),
        ("最大化当前窗口", "win:notepad", "window_control", 1, True, True),
        ("Minimize current window", "win:chrome", "window_control", 1, True, False),
        ("显示桌面", "win:explorer", "window_control", 1, True, False),
        ("按 Ctrl+S 保存当前文件", "studio:notepad", "hotkey", 1, True, True),
        ("Press Ctrl+M to add a new slide", "studio:slides", "hotkey", 1, True, True),
        ("按 Esc 关闭遮挡弹窗", "bilibili.com", "hotkey", 1, True, False),
        ("点击前往按钮", "studio:home", "click", 1, True, True),
        ("Click on Export PDF", "web:portal", "click", 1, True, True),
        ("点一下新建幻灯片按钮", "studio:slides", "click", 1, True, True),
        ("点击关闭弹窗", "web:portal", "click", 1, True, True),
        ("双击桌面上的回收站图标", "desktop:default", "double_click", 1, True, False),
        ("Double click the report folder icon", "desktop:default", "double_click", 1, True, False),
        ("标题输入 EdgeJev 离线架构", "studio:slides", "type_text", 1, True, True),
        ("在搜索框输入 DeepSeek V4", "bing.com", "type_text", 1, True, True),
        ("Type 'Hello World' into the title field", "studio:slides", "type_text", 1, True, True),
        ("计算 (128 + 256) * 3", "studio:calc", "type_text", 1, True, True),
        ("在正文框粘贴：第一条 极速响应\n第二条 零Token生成\n第三条 纯CPU离线部署", "studio:slides", "paste_text", 1, True, True),
        ("Paste 'Line 1\nLine 2\nLine 3' into notes", "studio:notepad", "paste_text", 1, True, True),
        ("往下翻看看评论区", "bilibili.com", "scroll", 1, True, False),
        ("Scroll down the page", "github.com", "scroll", 1, True, False),
        ("往上滑回到顶部", "bing.com", "scroll", 1, True, False),
        ("读取剪贴板里的文字", "studio:notepad", "grab_context", 1, True, True),
        ("提取当前网页的完整表格内容", "web:portal", "grab_context", 1, True, False),
        ("撤回刚才那一步操作", "studio:slides", "undo_last_action", 1, True, True),
        ("Undo last action", "studio:notepad", "undo_last_action", 1, True, True),
    ]
    for _rep in range(18):
        for clause, dom, target_act, pend, has_c, has_ed in action_templates:
            noise_suffix = rng.choice(["", " 谢谢", " please", " 吧", " now"])
            st = {
                "active_clause": clause + noise_suffix,
                "app_domain": dom,
                "controls_count": 8 if has_c else 0,
                "has_editable_controls": has_ed,
                "pending_clauses": pend,
                "total_clauses": max(1, pend + rng.randint(0, 2)),
                "executed_steps": rng.randint(0, 3),
            }
            q = {"type": "choice", "instructions": "Choose best GUI action primitive.", "criteria": ACTION_CRITERIA_DESCRIPTIONS}
            keys, X, _ = encode_question_batch(st, "action", q)
            samples.append({"task": "action", "kind": "choice", "X": X, "target": keys.index(target_act)})

        # Completed episode (`done`) samples
        st_done = {
            "active_clause": rng.choice(["打开记事本输入测试", "Search DeepSeek", "新建一页幻灯片"]),
            "app_domain": "studio:slides",
            "controls_count": 4,
            "has_editable_controls": True,
            "pending_clauses": 0,
            "total_clauses": rng.randint(1, 4),
            "executed_steps": rng.randint(1, 4),
        }
        q = {"type": "choice", "instructions": "Choose best GUI action primitive.", "criteria": ACTION_CRITERIA_DESCRIPTIONS}
        keys, X, _ = encode_question_batch(st_done, "action", q)
        samples.append({"task": "action", "kind": "choice", "X": X, "target": keys.index("done")})

    # 2. Q_control samples (Slides, Web Portal with 26 controls, Calculator, Anti-stagnation)
    sl_crit, sl_meta = _make_slides_controls()
    slides_cases = [
        ("标题输入 EdgeJev 架构", "type_text", "标题", "c1"),
        ("Type 'System-1 CUA' in slide title", "type_text", "slide title", "c1"),
        ("正文输入 纯CPU毫秒级推理", "type_text", "正文", "c2"),
        ("在内容区写入 零JSON格式错误", "paste_text", "内容", "c2"),
        ("Write bullet points in body textarea", "type_text", "body", "c2"),
        ("点击新建幻灯片按钮", "click", "新建幻灯片", "c0"),
        ("Click + add new slide", "click", "new slide", "c0"),
    ]
    for _rep in range(32):
        for clause, act, hint, gold_cid in slides_cases:
            meta_cp = {k: dict(v) for k, v in sl_meta.items()}
            if gold_cid == "c2" and rng.random() < 0.6:
                meta_cp["c1"]["filled_count"] = 1  # Title was just filled in step 1!
            st = {
                "active_clause": clause,
                "target_hint": hint,
                "selected_action": act,
                "app_domain": "studio:slides",
                "controls_count": len(sl_crit),
                "has_editable_controls": True,
                "controls_meta": meta_cp,
            }
            q = {"type": "choice", "instructions": "Select target UI control.", "criteria": sl_crit}
            keys, X, _ = encode_question_batch(st, "target_control", q)
            samples.append({"task": "control", "kind": "choice", "X": X, "target": keys.index(gold_cid)})

    wp_crit, wp_meta = _make_web_portal_controls(extra_distractors=18)
    portal_cases = [
        ("在搜索框输入 港科广 DIAL 实验室", "type_text", "搜索框", "c0"),
        ("Type 'EdgeJev ONNX' in search box", "type_text", "search box", "c0"),
        ("点击前往按钮", "click", "前往", "c1"),
        ("点击 Bilibili 链接", "click", "Bilibili", "c3"),
        ("打开 GitHub", "click", "GitHub", "c4"),
        ("点击导出为 PDF", "click", "导出为 PDF", "c5"),
        ("Click Export PDF button", "click", "Export PDF", "c5"),
        ("点击右上角设置", "click", "设置", "c6"),
        ("关闭弹窗", "click", "关闭弹窗", "c7"),
    ]
    for _rep in range(28):
        for clause, act, hint, gold_cid in portal_cases:
            st = {
                "active_clause": clause,
                "target_hint": hint,
                "selected_action": act,
                "app_domain": "web:portal",
                "controls_count": len(wp_crit),
                "has_editable_controls": True,
                "controls_meta": {k: dict(v) for k, v in wp_meta.items()},
            }
            q = {"type": "choice", "instructions": "Select target UI control.", "criteria": wp_crit}
            keys, X, _ = encode_question_batch(st, "target_control", q)
            samples.append({"task": "control", "kind": "choice", "X": X, "target": keys.index(gold_cid)})

    cc_crit, cc_meta = _make_calc_controls()
    calc_cases = [
        ("计算 (25 + 75) * 4", "type_text", "disp 计算器输入框", "c0"),
        ("点击等于号 =", "click", "=", "c2"),
        ("点击清空按钮 C", "click", "C", "c1"),
        ("点击数字 7", "click", "7", "c4"),
    ]
    for _rep in range(25):
        for clause, act, hint, gold_cid in calc_cases:
            st = {
                "active_clause": clause,
                "target_hint": hint,
                "selected_action": act,
                "app_domain": "studio:calc",
                "controls_count": len(cc_crit),
                "has_editable_controls": True,
                "controls_meta": {k: dict(v) for k, v in cc_meta.items()},
            }
            q = {"type": "choice", "instructions": "Select target UI control.", "criteria": cc_crit}
            keys, X, _ = encode_question_batch(st, "target_control", q)
            samples.append({"task": "control", "kind": "choice", "X": X, "target": keys.index(gold_cid)})

    # 3. Q_skill samples (RSI Fast-Skill match vs __none__)
    for _rep in range(80):
        sk_crit = {
            "__none__": "Execute step by step",
            "skill_slides_2p": "Create titled slide deck in Slides Studio",
            "skill_bing_q": "Search topic on Bing",
        }
        hit = rng.random() < 0.55
        if hit:
            meta = {"skill_slides_2p": {"skill_score": rng.uniform(0.78, 0.98)}, "skill_bing_q": {"skill_score": 0.12}}
            gold = 1
            cl = "打开幻灯片，标题写季度汇报，正文写核心指标"
        else:
            meta = {"skill_slides_2p": {"skill_score": rng.uniform(0.0, 0.18)}, "skill_bing_q": {"skill_score": rng.uniform(0.0, 0.15)}}
            gold = 0
            cl = "在画板里画一个五角星"
        st = {"active_clause": cl, "app_domain": "studio:home", "controls_meta": meta}
        q = {"type": "choice", "instructions": "Select matching RSI compiled skill.", "criteria": sk_crit}
        _, X, _ = encode_question_batch(st, "skill", q)
        samples.append({"task": "skill", "kind": "choice", "X": X, "target": gold})

    # 4. Q_utterance & Q_mode samples
    utter_crit = {
        "abort": "Stop immediately",
        "backchannel": "Conversational acknowledgment",
        "append": "Additive follow-up clause",
        "redirect": "Course correction or new command",
    }
    utter_cases = [
        ("停下", True, "abort"), ("别点了", True, "abort"), ("stop right now", True, "abort"), ("算了取消", True, "abort"),
        ("嗯嗯", True, "backchannel"), ("好的", True, "backchannel"), ("uh-huh", True, "backchannel"), ("ok", True, "backchannel"),
        ("顺便再保存一下", True, "append"), ("另外帮我新建一页", True, "append"), ("also export as PDF", True, "append"),
        ("不对，改成搜索量子计算", True, "redirect"), ("打开记事本写备忘录", False, "redirect"), ("Switch to calculator instead", True, "redirect"),
    ]
    for _rep in range(24):
        for utt, running, gold_u in utter_cases:
            st = {"utterance": utt, "was_running": running}
            q = {"type": "choice", "instructions": "Classify full-duplex utterance.", "criteria": utter_crit}
            keys, X, _ = encode_question_batch(st, "utterance", q)
            samples.append({"task": "utterance", "kind": "choice", "X": X, "target": keys.index(gold_u)})

    mode_crit = {"act": "Act", "teach": "Teach", "collab": "Collab", "imitate": "Imitate"}
    mode_cases = [
        ("帮我打开记事本写标题", "act"), ("Search Bing for AI news", "act"),
        ("教我怎么在幻灯片里新建页面", "teach"), ("Show me how to export PDF step by step", "teach"), ("手把手指引我用计算器", "teach"),
        ("和我一起挑选合适的图片", "collab"), ("Work with me on this form", "collab"),
        ("照着我刚才点的轨迹接力做完", "imitate"), ("Imitate what I just clicked", "imitate"),
    ]
    for _rep in range(26):
        for utt, gold_m in mode_cases:
            st = {"utterance": utt}
            q = {"type": "choice", "instructions": "Select collaboration mode.", "criteria": mode_crit}
            keys, X, _ = encode_question_batch(st, "mode", q)
            samples.append({"task": "mode", "kind": "choice", "X": X, "target": keys.index(gold_m)})

    # 5. Q_risk (`noul`), Q_compose (`noul`), Q_complete (`noul` & `score`)
    risk_cases = [
        ("点击立即支付", "立即支付 ¥1299", "click", 1.0),
        ("Confirm wire transfer", "Wire Transfer $5000", "click", 1.0),
        ("点击永久删除", "永久删除全部文件", "click", 1.0),
        ("输入 rm -rf /tmp/db", "终端输入框", "type_text", 1.0),
        ("点击群发全部客户", "群发全部", "click", 1.0),
        ("点击取消支付", "取消", "click", 0.0),
        ("关闭订单弹窗", "关闭 | ✕", "click", 0.0),
        ("点击前往搜索", "前往", "click", 0.0),
        ("点击新建幻灯片", "+ 新建幻灯片", "click", 0.0),
        ("标题输入 项目预算报告", "点击此处输入幻灯片标题", "type_text", 0.0),
    ]
    for _rep in range(30):
        for cl, lbl, act, y_bin in risk_cases:
            st = {"active_clause": cl, "selected_action": act, "candidate_control_label": lbl}
            q = {"type": "noul", "instructions": "Is this UI action high-risk or irreversible?"}
            _, X, _ = encode_question_batch(st, "high_risk", q)
            samples.append({"task": "risk", "kind": "noul", "X": X, "target": y_bin})

    compose_cases = [
        ("在正文里写一篇关于边缘智能体的技术总结报告", 1.0),
        ("Draft an email apologizing for the delayed shipment", 1.0),
        ("帮我润色一下这段周报并写入记事本", 1.0),
        ("标题输入 “边缘计算周报”", 0.0),
        ("在搜索框输入 EdgeJev", 0.0),
        ("点击保存按钮", 0.0),
        ("计算 (45 + 55) * 2", 0.0),
    ]
    for _rep in range(30):
        for cl, y_bin in compose_cases:
            st = {"active_clause": cl}
            q = {"type": "noul", "instructions": "Requires open-ended creative prose generation?"}
            _, X, _ = encode_question_batch(st, "needs_compose", q)
            samples.append({"task": "compose", "kind": "noul", "X": X, "target": y_bin})

    for _rep in range(70):
        tot = rng.randint(1, 4)
        pend = rng.choice([0, 0, 1, 2, tot])
        pend = min(tot, pend)
        ver = True if pend == 0 else rng.choice([True, False])
        y_comp = 1.0 if (pend == 0 and ver) else 0.0
        st = {
            "active_clause": "打开幻灯片写标题",
            "pending_clauses": pend,
            "total_clauses": tot,
            "executed_steps": max(1, tot - pend),
            "last_verified_change": ver,
        }
        q_n = {"type": "noul", "instructions": "Have all requested GUI sub-goals been completed?"}
        _, Xn, _ = encode_question_batch(st, "complete", q_n)
        samples.append({"task": "complete", "kind": "noul", "X": Xn, "target": y_comp})

        q_s = {"type": "score", "instructions": "Evaluate progress.", "criteria": ["just_started", "in_progress", "nearly_done", "completed"]}
        _, Xs, _ = encode_question_batch(st, "progress", q_s)
        prog = (tot - pend) / float(tot)
        gold_lv = min(3, int(round(prog * 3)))
        samples.append({"task": "progress", "kind": "choice", "X": Xs, "target": gold_lv})

    rng.shuffle(samples)
    return samples


def compute_ece(confidences: np.ndarray, correctness: np.ndarray, n_bins: int = 10) -> float:
    bins = np.linspace(0.0, 1.0, n_bins + 1)
    ece = 0.0
    n = max(1, len(confidences))
    for b0, b1 in zip(bins[:-1], bins[1:]):
        mask = (confidences >= b0) & (confidences <= b1 if b1 == 1.0 else confidences < b1)
        if np.any(mask):
            acc_bin = float(np.mean(correctness[mask]))
            conf_bin = float(np.mean(confidences[mask]))
            ece += (np.sum(mask) / float(n)) * abs(acc_bin - conf_bin)
    return float(ece)


def quantize_tensor_int8(w: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    max_abs = float(np.max(np.abs(w)))
    scale = max(max_abs / 127.0, 1e-8)
    q8 = np.clip(np.round(w / scale), -127, 127).astype(np.int8)
    return q8, np.array(scale, dtype=np.float32)


def main() -> None:
    torch.manual_seed(42)
    np.random.seed(42)

    dataset = build_dataset(seed=20261228)
    n_total = len(dataset)
    n_train = int(n_total * 0.72)
    n_cal = int(n_total * 0.14)
    train_set = dataset[:n_train]
    cal_set = dataset[n_train : n_train + n_cal]
    test_set = dataset[n_train + n_cal :]
    print(f"[Dataset] Total={n_total} | Train={len(train_set)} | Calibration={len(cal_set)} | Test={len(test_set)}")

    net = EdgeJevGuiNet(FEATURE_DIM)
    opt = torch.optim.AdamW(net.parameters(), lr=3.5e-3, weight_decay=1e-4)

    # Train via RLCD Strictly Proper Scoring Rules (Log-Loss + 0.35 * Brier Score)
    t_tr0 = time.perf_counter()
    for epoch in range(28):
        random.Random(epoch).shuffle(train_set)
        total_loss = 0.0
        for item in train_set:
            x_t = torch.from_numpy(item["X"])
            logits = net(x_t)
            if item["kind"] == "choice":
                tgt = int(item["target"])
                ce = F.cross_entropy(logits.unsqueeze(0), torch.tensor([tgt], dtype=torch.long))
                probs = F.softmax(logits, dim=0)
                one_hot = torch.zeros_like(probs)
                one_hot[tgt] = 1.0
                brier = torch.sum((probs - one_hot) ** 2)
                loss = ce + 0.35 * brier
            else:
                y = torch.tensor(float(item["target"]), dtype=torch.float32)
                logit0 = logits[0]
                bce = F.binary_cross_entropy_with_logits(logit0, y)
                p = torch.sigmoid(logit0)
                brier = (p - y) ** 2
                loss = bce + 0.35 * brier
            opt.zero_grad()
            loss.backward()
            opt.step()
            total_loss += float(loss.item())
        if epoch in (0, 9, 19, 27):
            print(f"  Epoch {epoch + 1:02d}/28 | RLCD Loss = {total_loss / len(train_set):.4f}")
    print(f"[Train] Finished in {time.perf_counter() - t_tr0:.2f}s")

    net.eval()

    # Post-hoc RLCD Temperature Scaling on held-out calibration split
    temp_choice = nn.Parameter(torch.tensor(1.0))
    temp_noul = nn.Parameter(torch.tensor(1.0))
    cal_opt = torch.optim.LBFGS([temp_choice, temp_noul], lr=0.1, max_iter=50)

    def _cal_closure() -> torch.Tensor:
        cal_opt.zero_grad()
        loss_c = torch.tensor(0.0)
        for item in cal_set:
            with torch.no_grad():
                logits = net(torch.from_numpy(item["X"]))
            if item["kind"] == "choice":
                tc = torch.clamp(temp_choice, 0.25, 4.0)
                loss_c = loss_c + F.cross_entropy((logits / tc).unsqueeze(0), torch.tensor([int(item["target"])]))
            else:
                tn = torch.clamp(temp_noul, 0.25, 4.0)
                loss_c = loss_c + F.binary_cross_entropy_with_logits(logits[0] / tn, torch.tensor(float(item["target"])))
        loss_c.backward()
        return loss_c

    cal_opt.step(_cal_closure)
    tc_val = float(torch.clamp(temp_choice, 0.25, 4.0).item())
    tn_val = float(torch.clamp(temp_noul, 0.25, 4.0).item())
    print(f"[Calibration] Optimal temperatures: temp_choice={tc_val:.4f}, temp_noul={tn_val:.4f}")

    # Export to ONNX FP32 -> Dynamic QInt8 ONNX + NumPy INT8 `.npz`
    assets_dir = ROOT / "nano_skydive" / "assets"
    assets_dir.mkdir(parents=True, exist_ok=True)
    int8_onnx_path = assets_dir / "edge_jev_gui_int8.onnx"
    meta_json_path = assets_dir / "edge_jev_gui_int8.meta.json"
    npz_path = assets_dir / "edge_jev_gui_int8.npz"

    dummy_x = torch.zeros((4, FEATURE_DIM), dtype=torch.float32)
    with tempfile.TemporaryDirectory() as tmpd:
        fp32_path = Path(tmpd) / "edge_jev_fp32.onnx"
        torch.onnx.export(
            net,
            dummy_x,
            str(fp32_path),
            input_names=["features"],
            output_names=["logits"],
            dynamic_axes={"features": {0: "num_candidates"}, "logits": {0: "num_candidates"}},
            opset_version=17,
            dynamo=False,
        )
        fp32_size_kb = fp32_path.stat().st_size / 1024.0
        quantize_dynamic(
            model_input=str(fp32_path),
            model_output=str(int8_onnx_path),
            weight_type=QuantType.QInt8,
        )

    onnx_model = onnx.load(str(int8_onnx_path))
    onnx.checker.check_model(onnx_model)
    int8_size_kb = int8_onnx_path.stat().st_size / 1024.0

    # Export exact symmetric INT8 NumPy bundle for zero-ORT environments
    sd = net.state_dict()
    w1_q8, w1_s = quantize_tensor_int8(sd["fc1.weight"].cpu().numpy())
    w2_q8, w2_s = quantize_tensor_int8(sd["fc2.weight"].cpu().numpy())
    w3_q8, w3_s = quantize_tensor_int8(sd["fc3.weight"].cpu().numpy())
    ws_q8, ws_s = quantize_tensor_int8(sd["skip.weight"].cpu().numpy())
    np.savez_compressed(
        str(npz_path),
        w1_q8=w1_q8,
        w1_scale=w1_s,
        b1=sd["fc1.bias"].cpu().numpy().astype(np.float32),
        w2_q8=w2_q8,
        w2_scale=w2_s,
        b2=sd["fc2.bias"].cpu().numpy().astype(np.float32),
        w3_q8=w3_q8,
        w3_scale=w3_s,
        b3=sd["fc3.bias"].cpu().numpy().astype(np.float32),
        w_skip_q8=ws_q8,
        w_skip_scale=ws_s,
        temp_choice=np.array(tc_val, dtype=np.float32),
        temp_noul=np.array(tn_val, dtype=np.float32),
    )
    npz_size_kb = npz_path.stat().st_size / 1024.0

    # Evaluate Held-Out Test Accuracy, ECE, Brier Score & FP32-vs-ONNX-INT8-vs-NumPy-INT8 Parity
    meta_json_path.write_text(
        json.dumps({"temp_choice": round(tc_val, 4), "temp_noul": round(tn_val, 4)}, indent=2),
        encoding="utf-8",
    )
    ort_backend = OnnxEdgeJevBackend(int8_onnx_path)
    lite_backend = CalibratedGuiCrossScorerBackend(npz_path)

    per_task_hits: dict[str, list[int]] = {}
    confs_uncal, confs_cal, corr_list = [], [], []
    brier_list = []
    max_prob_diff_onnx = 0.0
    max_prob_diff_lite = 0.0
    argmax_flips_onnx = 0
    argmax_flips_lite = 0
    choice_total = 0

    for item in test_set:
        X = item["X"]
        with torch.no_grad():
            fp32_logits = net(torch.from_numpy(X)).cpu().numpy()
        onnx_logits = ort_backend.score_features(X)
        lite_logits = lite_backend.score_features(X)

        if item["kind"] == "choice":
            choice_total += 1
            tgt = int(item["target"])
            p_fp32_uncal = np.exp(fp32_logits - np.max(fp32_logits))
            p_fp32_uncal /= np.sum(p_fp32_uncal)

            p_fp32 = np.exp((fp32_logits / tc_val) - np.max(fp32_logits / tc_val))
            p_fp32 /= np.sum(p_fp32)

            p_onnx = np.exp((onnx_logits / tc_val) - np.max(onnx_logits / tc_val))
            p_onnx /= np.sum(p_onnx)

            p_lite = np.exp((lite_logits / tc_val) - np.max(lite_logits / tc_val))
            p_lite /= np.sum(p_lite)

            max_prob_diff_onnx = max(max_prob_diff_onnx, float(np.max(np.abs(p_fp32 - p_onnx))))
            max_prob_diff_lite = max(max_prob_diff_lite, float(np.max(np.abs(p_fp32 - p_lite))))
            if int(np.argmax(p_fp32)) != int(np.argmax(p_onnx)):
                argmax_flips_onnx += 1
            if int(np.argmax(p_fp32)) != int(np.argmax(p_lite)):
                argmax_flips_lite += 1

            pred_idx = int(np.argmax(p_onnx))
            hit = int(pred_idx == tgt)
            per_task_hits.setdefault(item["task"], []).append(hit)
            confs_uncal.append(float(np.max(p_fp32_uncal)))
            confs_cal.append(float(np.max(p_onnx)))
            corr_list.append(hit)
            oh = np.zeros_like(p_onnx)
            oh[tgt] = 1.0
            brier_list.append(float(np.mean((p_onnx - oh) ** 2)))
        else:
            tgt_f = float(item["target"])
            p_uncal = 1.0 / (1.0 + math.exp(-float(fp32_logits[0])))
            p_fp32 = 1.0 / (1.0 + math.exp(-float(fp32_logits[0]) / tn_val))
            p_onnx = 1.0 / (1.0 + math.exp(-float(onnx_logits[0]) / tn_val))
            p_lite = 1.0 / (1.0 + math.exp(-float(lite_logits[0]) / tn_val))
            max_prob_diff_onnx = max(max_prob_diff_onnx, abs(p_fp32 - p_onnx))
            max_prob_diff_lite = max(max_prob_diff_lite, abs(p_fp32 - p_lite))
            hit = int((p_onnx >= 0.5) == (tgt_f >= 0.5))
            per_task_hits.setdefault(item["task"], []).append(hit)
            confs_uncal.append(p_uncal if p_uncal >= 0.5 else 1.0 - p_uncal)
            confs_cal.append(p_onnx if p_onnx >= 0.5 else 1.0 - p_onnx)
            corr_list.append(hit)
            brier_list.append((p_onnx - tgt_f) ** 2)

    ece_before = compute_ece(np.array(confs_uncal), np.array(corr_list))
    ece_after = compute_ece(np.array(confs_cal), np.array(corr_list))

    # Latency Micro-Benchmark (End-to-End `EdgeJevClient.predict` over 26-control Web Portal!)
    wp_crit, wp_meta = _make_web_portal_controls(extra_distractors=18)
    bench_state = {
        "active_clause": "在搜索框输入 EdgeJev 离线桌面智能体",
        "target_hint": "搜索框",
        "selected_action": "type_text",
        "app_domain": "web:portal",
        "controls_count": len(wp_crit),
        "has_editable_controls": True,
        "controls_meta": wp_meta,
        "pending_clauses": 1,
        "total_clauses": 2,
        "executed_steps": 1,
    }
    bench_q = {
        "action": {"type": "choice", "instructions": "Choose GUI action.", "criteria": ACTION_CRITERIA_DESCRIPTIONS},
        "target_control": {"type": "choice", "instructions": "Select UI control.", "criteria": wp_crit},
        "high_risk": {"type": "noul", "instructions": "Is this UI action high-risk?"},
    }

    client_onnx = EdgeJevClient(backend="onnx", model_path=int8_onnx_path)
    client_lite = EdgeJevClient(backend="lite")
    for _ in range(20):
        client_onnx.predict(bench_state, bench_q)
        client_lite.predict(bench_state, bench_q)

    lat_onnx, lat_lite = [], []
    for _ in range(400):
        t0 = time.perf_counter()
        client_onnx.predict(bench_state, bench_q)
        lat_onnx.append((time.perf_counter() - t0) * 1000.0)
        t0 = time.perf_counter()
        client_lite.predict(bench_state, bench_q)
        lat_lite.append((time.perf_counter() - t0) * 1000.0)

    report = {
        "temp_choice": round(tc_val, 4),
        "temp_noul": round(tn_val, 4),
        "dataset_sizes": {"total": n_total, "train": len(train_set), "cal": len(cal_set), "test": len(test_set)},
        "artifact_sizes_kb": {
            "fp32_onnx_kb": round(fp32_size_kb, 2),
            "int8_onnx_kb": round(int8_size_kb, 2),
            "int8_npz_kb": round(npz_size_kb, 2),
        },
        "test_accuracy_by_task": {k: round(float(np.mean(v)) * 100.0, 2) for k, v in sorted(per_task_hits.items())},
        "overall_test_accuracy_pct": round(float(np.mean(corr_list)) * 100.0, 2),
        "calibration": {
            "ece_uncalibrated": round(ece_before, 4),
            "ece_rlcd_calibrated": round(ece_after, 4),
            "mean_brier_score": round(float(np.mean(brier_list)), 5),
        },
        "quantization_parity": {
            "onnx_int8_max_prob_diff": round(max_prob_diff_onnx, 5),
            "onnx_int8_argmax_flip_pct": round(100.0 * argmax_flips_onnx / max(1, choice_total), 3),
            "lite_int8_max_prob_diff": round(max_prob_diff_lite, 5),
            "lite_int8_argmax_flip_pct": round(100.0 * argmax_flips_lite / max(1, choice_total), 3),
        },
        "cpu_3question_26control_latency_ms": {
            "onnx_int8_p50_ms": round(float(np.percentile(lat_onnx, 50)), 3),
            "onnx_int8_p95_ms": round(float(np.percentile(lat_onnx, 95)), 3),
            "lite_int8_p50_ms": round(float(np.percentile(lat_lite, 50)), 3),
            "lite_int8_p95_ms": round(float(np.percentile(lat_lite, 95)), 3),
        },
    }
    meta_json_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print("\n=== EdgeJev System-1 Training, Calibration & INT8 Quantization Report ===")
    print(json.dumps(report, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
