"""
Integrated Context-Aware Gemini AI Video Editing Assistant Panel (Phase 13E).
Provides async natural-language editing, category-aware creative direction,
structured whitelisted proposal cards, isolated low-res previewing,
approve/reject/revise controls, conversational memory, and strict API budget indicators.
"""

from __future__ import annotations

import html
import uuid
from pathlib import Path
from typing import Optional
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from config.settings import get_settings
from core.ai_assistant import AI_DIRECTOR_CATEGORIES, AIEditProposal
from core.creative_timeline import AssistantTurn, CreativeProject
from core.visual_analyzer import check_gemini_connectivity
from ui.components import GlideSelect, HyperionPromptBar, LatticeLoader, StatefulButton
from ui.theme import CONTROL_H, PALETTE, SPACING, update_badge
from ui.timeline.timeline_model import TimelineItemRef, TimelineModel
from ui.workers.ai_workers import AIPlanWorker, AIWorkerPool


class GeminiAssistantPanel(QWidget):
    """Right-bottom dockable AI Copilot connected live to TimelineModel & Program Monitor."""

    proposal_preview_ready = Signal(str, float)  # preview_video_path, seek_to_sec
    proposal_applied = Signal(str)               # description
    status_notice = Signal(str)

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._active_project: Optional[CreativeProject] = None
        self._model: Optional[TimelineModel] = None
        self._workers = AIWorkerPool(self)
        self._selected_item: Optional[TimelineItemRef] = None
        self._pending_proposal: Optional[AIEditProposal] = None
        self._active_req_id: Optional[str] = None
        self._last_prompt_draft: str = ""
        self._last_prompt_attachments: list[str] = []
        self._client_factory_override = None  # Used cleanly in deterministic automated tests

        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 3, 6, 3)
        layout.setSpacing(3)

        # ---- Header: Title + API Mode Badge + Live Usage Counter ----
        head = QHBoxLayout()
        head.setSpacing(4)
        lbl = QLabel("HYPERION AI")
        lbl.setObjectName("sectionHeader")
        head.addWidget(lbl)
        head.addStretch(1)

        self.usage_badge = QLabel("0/20")
        self.usage_badge.setObjectName("badgeInfo")
        self.usage_badge.setToolTip("Today's Gemini API calls vs free-tier daily cap")
        head.addWidget(self.usage_badge)

        self.mode_badge = QLabel("OFFLINE SAFE")
        self.mode_badge.setObjectName("badgeWarning")
        head.addWidget(self.mode_badge)

        self.clear_btn = QPushButton("×")
        self.clear_btn.setObjectName("ghostButton")
        self.clear_btn.setFixedSize(22, 22)
        self.clear_btn.setToolTip("Clear conversation history for this project")
        self.clear_btn.clicked.connect(self.clear_conversation)
        head.addWidget(self.clear_btn)
        layout.addLayout(head)

        # ---- Context & Category Strip ----
        self._ctx_wrap = QWidget()
        ctx_row = QHBoxLayout(self._ctx_wrap)
        ctx_row.setContentsMargins(0, 0, 0, 0)
        ctx_row.setSpacing(SPACING["xs"] + 2)
        self.context_lbl = QLabel("No Project")
        self.context_lbl.setObjectName("mutedText")
        self.context_lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.context_lbl.setMinimumWidth(68)
        ctx_row.addWidget(self.context_lbl, 1)

        self.category_combo = QComboBox()
        for k, meta in AI_DIRECTOR_CATEGORIES.items():
            self.category_combo.addItem(meta["label"], k)
        self.category_combo.setToolTip("Creative editing strategy by video category")
        self.category_select = GlideSelect.from_combo(
            self.category_combo,
            size="sm",
            menu_width=176,
            aria_label="AI Director Video Category",
        )
        self.category_select.setMaximumWidth(112)
        ctx_row.addWidget(self.category_select)

        self.frame_ctx_chk = QCheckBox("Frame")
        self.frame_ctx_chk.setToolTip("Include ONE <=426px keyframe image when online Gemini is enabled (never raw video)")
        self.frame_ctx_chk.toggled.connect(lambda en: self.prompt_bar.set_include_frame(en) if hasattr(self, "prompt_bar") else None)
        ctx_row.addWidget(self.frame_ctx_chk)
        layout.addWidget(self._ctx_wrap)

        # ---- Scrollable Middle: Chat History + Proposal Card (never overflows onto Timeline) ----
        self._body_scroll = QScrollArea(self)
        self._body_scroll.setWidgetResizable(True)
        self._body_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._body_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._body_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        body_w = QWidget()
        body_lay = QVBoxLayout(body_w)
        body_lay.setContentsMargins(0, 0, 2, 0)
        body_lay.setSpacing(4)

        self.transcript = QTextBrowser()
        self.transcript.setReadOnly(True)
        self.transcript.setOpenLinks(False)
        self.transcript.setMinimumHeight(40)
        body_lay.addWidget(self.transcript, 1)

        # ---- Active Proposal Card (Hidden until AI proposes structured changes) ----
        self.proposal_card = QFrame()
        self.proposal_card.setObjectName("proposalCard")
        self.proposal_card.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        pc_lay = QVBoxLayout(self.proposal_card)
        pc_lay.setContentsMargins(5, 4, 5, 4)
        pc_lay.setSpacing(3)

        pc_head = QHBoxLayout()
        self.prop_source_lbl = QLabel("PROPOSED CHANGES (AWAITING APPROVAL)")
        self.prop_source_lbl.setObjectName("badgeInfo")
        self.prop_source_lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.prop_preview_state = QLabel("")
        self.prop_preview_state.setObjectName("mutedText")
        pc_head.addWidget(self.prop_source_lbl, 1)
        pc_head.addWidget(self.prop_preview_state)
        pc_lay.addLayout(pc_head)

        self.prop_diff_box = QPlainTextEdit()
        self.prop_diff_box.setReadOnly(True)
        self.prop_diff_box.setMaximumHeight(54)
        pc_lay.addWidget(self.prop_diff_box)

        pc_btns = QHBoxLayout()
        pc_btns.setSpacing(3)
        self.approve_btn = StatefulButton("Approve", role="primaryButton")
        self.approve_btn.setToolTip("Approve & apply proposed AI actions (Ctrl+Z to undo)")
        self.approve_btn.clicked.connect(self.approve_pending_proposal)

        self.preview_prop_btn = StatefulButton("Preview", role="cyprusButton")
        self.preview_prop_btn.clicked.connect(self.preview_pending_proposal)

        self.revise_btn = QPushButton("Revise")
        self.revise_btn.setToolTip("Revise this AI proposal with follow-up feedback")
        self.revise_btn.clicked.connect(self._prompt_revise_proposal)

        self.reject_btn = QPushButton("Reject")
        self.reject_btn.setObjectName("dangerButton")
        self.reject_btn.clicked.connect(self.reject_pending_proposal)

        for b in (self.approve_btn, self.preview_prop_btn, self.revise_btn, self.reject_btn):
            b.setFixedHeight(CONTROL_H["sm"])
            b.setMinimumWidth(0)
            pc_btns.addWidget(b)
        pc_lay.addLayout(pc_btns)

        self.proposal_card.setVisible(False)
        body_lay.addWidget(self.proposal_card)
        self._body_scroll.setWidget(body_w)
        layout.addWidget(self._body_scroll, 1)

        # ---- Quick Prompt Chips + Suggest Edits Director CTA ----
        self._chips_wrap = QWidget()
        chips = QHBoxLayout(self._chips_wrap)
        chips.setContentsMargins(0, 0, 0, 0)
        chips.setSpacing(3)
        self.suggest_btn = StatefulButton("Suggest", role="cyprusButton")
        self.suggest_btn.setMinimumWidth(0)
        self.suggest_btn.setFixedHeight(CONTROL_H["chip"])
        self.suggest_btn.setToolTip("Analyze current project context and propose editing recommendations")
        self.suggest_btn.clicked.connect(self.request_project_suggestions)
        chips.addWidget(self.suggest_btn)
        for label, prompt in (
            ("Cinematic", "Make this clip more cinematic"),
            ("Warm", "Make this selected shot warmer, increase contrast slightly and add a subtle vignette"),
            ("Zoom", "Apply a smooth zoom-in"),
            ("Captions", "Add professional animated captions"),
        ):
            btn = QPushButton(label)
            btn.setObjectName("chipButton")
            btn.setMinimumWidth(0)
            btn.setFixedHeight(CONTROL_H["chip"])
            btn.clicked.connect(lambda _=False, txt=prompt: self.submit_instruction(txt))
            chips.addWidget(btn)
        layout.addWidget(self._chips_wrap)

        # ---- Input & Status Row ----
        self.status_bar_row = QHBoxLayout()
        self.status_bar_row.setContentsMargins(0, 0, 0, 0)
        self.status_bar_row.setSpacing(6)
        self.thinking_loader = LatticeLoader(pattern="orbit", grid=3, cell_size=4, gap=2, hide_when_idle=True, show_timer=False)
        self.status_bar_row.addWidget(self.thinking_loader, 0)
        self.state_badge = QLabel("Offline mode")
        self.state_badge.setObjectName("badgeWarning")
        self.state_badge.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self.state_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.state_badge.setToolTip("Current AI Director workflow state")
        self.status_bar_row.addWidget(self.state_badge, 0)
        self.busy_lbl = QLabel("Open a project to begin.")
        self.busy_lbl.setObjectName("mutedText")
        self.busy_lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.busy_lbl.setMinimumWidth(10)
        self.cancel_btn = QPushButton("Cancel")
        self.cancel_btn.setObjectName("dangerButton")
        self.cancel_btn.setFixedHeight(22)
        self.cancel_btn.setVisible(False)
        self.cancel_btn.clicked.connect(self._cancel_active_request)
        self.status_bar_row.addWidget(self.busy_lbl, 1)
        self.status_bar_row.addWidget(self.cancel_btn, 0)
        layout.addLayout(self.status_bar_row)

        # ---- HYPERION AI Instructor Bar (replaces single-line QLineEdit) ----
        self.prompt_bar = HyperionPromptBar(self)
        self.prompt_bar.send_requested.connect(self._on_prompt_bar_send)
        self.prompt_bar.stop_requested.connect(self._cancel_active_request)
        self.prompt_bar.notice.connect(self.status_notice.emit)
        layout.addWidget(self.prompt_bar)

        # Compatibility aliases for existing callers / automated tests
        self.prompt_input = self.prompt_bar.prompt_input
        self.send_btn = self.prompt_bar.send_btn

        self.refresh_safety_status()

    # ------------------------------------------------------------------
    # Timeline & Context Binding
    # ------------------------------------------------------------------
    def bind_timeline(self, model: TimelineModel) -> None:
        self._model = model
        model.selection_changed.connect(self._on_selection_changed)
        model.playhead_changed.connect(lambda _s: self._refresh_context_label())
        model.timeline_changed.connect(self._refresh_context_label)

    def _on_selection_changed(self, keys: list) -> None:
        if self._model is not None and keys:
            self._selected_item = self._model.find_item(*keys[0])
        else:
            self._selected_item = None
        self._refresh_context_label()

    def _refresh_context_label(self) -> None:
        proj = self._active_project
        if proj is None:
            self.context_lbl.setText("No Project")
            return
        ph = self._model.playhead_sec if self._model else 0.0
        if self._selected_item is not None:
            it = self._selected_item
            self.context_lbl.setText(f"{it.kind.title()} #{it.item_id}")
            self.context_lbl.setToolTip(f"Target: {it.kind.title()} #{it.item_id} ({it.label}) @ {ph:.1f}s | {proj.aspect_ratio}")
        else:
            self.context_lbl.setText(f"{len(proj.clips)} clips • {ph:.1f}s")
            self.context_lbl.setToolTip(f"Target: Project ({len(proj.clips)} clips) @ {ph:.1f}s | {proj.aspect_ratio}")

    def _set_proposal_layout_mode(self, showing_proposal: bool) -> None:
        compact = showing_proposal and self.height() < 360
        self.proposal_card.setVisible(showing_proposal)
        self.transcript.setVisible(not compact)
        self._ctx_wrap.setVisible(not compact)
        self._chips_wrap.setVisible(not compact)
        self._body_scroll.verticalScrollBar().setValue(0)
        if self.layout() is not None:
            self.layout().activate()

    def _set_director_state(self, label: str, tone: str, detail: str = "") -> None:
        update_badge(self.state_badge, label, tone)
        self.state_badge.ensurePolished()
        self.busy_lbl.setText(detail)
        self.status_bar_row.invalidate()
        self.status_bar_row.activate()

    def _sync_idle_state(self) -> None:
        if self._active_req_id is not None:
            return
        if self._pending_proposal is not None:
            self._set_director_state("Waiting for approval", "info", "Review, preview, revise, approve, or reject.")
            return
        if self._active_project is None:
            self._set_director_state("Offline mode" if not get_settings().gemini_allow_api else "Ready", "warning", "Open a project to activate AI Director.")
            return
        settings = get_settings()
        gem = check_gemini_connectivity(probe_live=False, allow_api=settings.gemini_allow_api)
        if gem["api_allowed"] and gem["key_configured"]:
            self._set_director_state("Ready", "success", f"Project ready • {len(self._active_project.clips)} clip(s) • Gemini opt-in active")
        else:
            self._set_director_state("Offline mode", "warning", f"Ready offline • {len(self._active_project.clips)} clip(s) • {len(self._active_project.media_bin)} media")

    def refresh_safety_status(self) -> None:
        settings = get_settings()
        gem = check_gemini_connectivity(probe_live=False, allow_api=settings.gemini_allow_api)
        self.usage_badge.setText(f"{gem['daily_calls_used']}/{settings.gemini_daily_call_limit}")
        if gem["api_allowed"] and gem["key_configured"]:
            update_badge(self.mode_badge, "GEMINI OPT-IN", "success")
        else:
            update_badge(self.mode_badge, "OFFLINE SAFE", "warning")
        if hasattr(self, "prompt_bar"):
            self.prompt_bar.refresh_models()
        self._refresh_context_label()
        self._sync_idle_state()

    def update_project(self, project: Optional[CreativeProject]) -> None:
        prev_id = id(self._active_project) if self._active_project is not None else None
        self._active_project = project
        if id(project) != prev_id:
            self._pending_proposal = None
            self._set_proposal_layout_mode(False)
            self._render_conversation()
        has_proj = project is not None
        self.prompt_bar.set_project_enabled(has_proj)
        self.clear_btn.setEnabled(has_proj)
        if hasattr(self, "suggest_btn"):
            self.suggest_btn.setEnabled(has_proj)
        self._refresh_context_label()
        self._sync_idle_state()

    def request_project_suggestions(self) -> Optional[str]:
        """One-click AI Director analysis generating context-aware editing suggestions."""
        if self._active_project is None:
            self._set_director_state("Error", "danger", "Open or create a project before requesting suggestions.")
            self.status_notice.emit("AI Director: open or create a project first.")
            return None
        cat_label = self.category_combo.currentText() or "Auto Detect"
        return self.submit_instruction(
            f"Analyze my project context and suggest concrete editing improvements for a {cat_label} edit."
        )

    def _render_conversation(self) -> None:
        proj = self._active_project
        settings = get_settings()
        mode_text = (
            f"Online opt-in ({settings.gemini_model})"
            if settings.gemini_allow_api
            else "Offline safe (gemini_allow_api=False)"
        )
        badge_bg = PALETTE["success_soft"] if settings.gemini_allow_api else PALETTE["warning_soft"]
        badge_fg = PALETTE["success_text"] if settings.gemini_allow_api else PALETTE["warning_text"]
        blocks = [
            f"<div style='margin:0 0 4px 0; padding:3px 6px; background:{badge_bg}; "
            f"border-radius:4px; color:{badge_fg}; font-size:7.6pt;'>"
            f"<b>[Policy]</b> {html.escape(mode_text)}</div>"
        ]
        if proj is None:
            blocks.append(
                f"<div style='color:{PALETTE['text_muted']}; padding:6px;'>Open or create a project to chat with AI Director.</div>"
            )
            self.transcript.setHtml("".join(blocks))
            return

        blocks.append(
            f"<div style='color:{PALETTE['cyprus_text']}; font-size:8pt; margin-bottom:4px;'>"
            f"<b>[Project]</b> {html.escape(proj.project_name)} ({len(proj.clips)} clips, {html.escape(proj.aspect_ratio)})</div>"
        )
        for turn in proj.assistant_history:
            esc = html.escape(turn.text)
            st = (turn.status or "").upper()
            if turn.role == "user":
                blocks.append(
                    f"<div style='margin:4px 0; padding:5px 8px; background:{PALETTE['cyprus_soft']}; "
                    f"border-left:2px solid {PALETTE['brand_sand']}; border-radius:4px; color:{PALETTE['text_primary']};'>"
                    f"<b style='color:{PALETTE['brand_sand']};'>You:</b> {esc}</div>"
                )
            elif st == "APPROVED":
                blocks.append(
                    f"<div style='margin:4px 0; padding:5px 8px; background:{PALETTE['success_soft']}; "
                    f"border-left:3px solid {PALETTE['success']}; border-radius:4px; color:{PALETTE['success_text']};'>"
                    f"<b>Approved ({html.escape(turn.source_mode or 'PLANNER')}):</b> {esc}</div>"
                )
            elif st in ("BLOCKED", "REJECTED", "ERROR"):
                blocks.append(
                    f"<div style='margin:4px 0; padding:5px 8px; background:{PALETTE['danger_soft']}; "
                    f"border-left:3px solid {PALETTE['danger']}; border-radius:4px; color:{PALETTE['danger_text']};'>"
                    f"<b>{html.escape(st.title())} ({html.escape(turn.source_mode or 'PLANNER')}):</b> {esc}</div>"
                )
            else:
                blocks.append(
                    f"<div style='margin:4px 0; padding:5px 8px; background:{PALETTE['bg_elevated']}; "
                    f"border-left:3px solid {PALETTE['accent']}; border-radius:4px; color:{PALETTE['text_primary']};'>"
                    f"<b style='color:{PALETTE['accent_text']};'>AI ({html.escape(turn.source_mode or 'PLANNER')}):</b> {esc}</div>"
                )
        self.transcript.setHtml("".join(blocks))
        sb = self.transcript.verticalScrollBar()
        sb.setValue(sb.maximum())

    # ------------------------------------------------------------------
    # Async Request Submission & Proposal Lifecycle
    # ------------------------------------------------------------------
    def _on_prompt_bar_send(self, text: str, meta: dict) -> None:
        self.frame_ctx_chk.blockSignals(True)
        self.frame_ctx_chk.setChecked(bool(meta.get("include_frame", False)))
        self.frame_ctx_chk.blockSignals(False)
        self._handle_prompt_or_command(
            text,
            model_override=meta.get("model") or None,
            thinking_level=meta.get("effort") or None,
            attachments=meta.get("attachments") or [],
            include_frame_context=bool(meta.get("include_frame", False)),
        )

    def _handle_prompt_or_command(
        self,
        raw_text: str,
        *,
        model_override: Optional[str] = None,
        thinking_level: Optional[str] = None,
        attachments: Optional[list[str]] = None,
        include_frame_context: Optional[bool] = None,
    ) -> Optional[str]:
        txt = raw_text.strip()
        if not txt and not attachments:
            return None
        low = txt.lower()
        proj = self._active_project
        if low.startswith("/help"):
            self._append_local_info(
                "HYPERION Slash Commands: /explain (inspect clip/project), /summarize (digest timeline & thread), "
                "/pauses (detect silences), /captions (animated SRT captions), /grade (cinematic look), /help. "
                "Offline safe mode stays active unless explicitly opted in under Settings."
            )
            return None
        if low.startswith("/summarize") and proj is not None:
            dur = self._model.sequence_duration() if self._model else 0.0
            turns = len(proj.assistant_history)
            self._append_local_info(
                f"Project Summary: '{proj.project_name}' • {len(proj.clips)} clip(s) • "
                f"{dur:.2f}s @ {proj.fps:.0f}fps • {proj.aspect_ratio} ({proj.quality}) • "
                f"Approval: {proj.approval_status} • Chat turns: {turns}."
            )
            return None
        if low.startswith("/explain") and proj is not None:
            if self._selected_item is not None:
                it = self._selected_item
                self._append_local_info(
                    f"Selected {it.kind.title()} #{it.item_id} '{it.label}': "
                    f"start={it.start_sec:.2f}s, duration={it.duration_sec:.2f}s, track={it.track_id}, gain={it.gain:.2f}."
                )
            else:
                self._append_local_info(
                    f"Project '{proj.project_name}' has {len(proj.clips)} clip(s), "
                    f"{len(proj.audio_tracks)} audio track(s), and {len(proj.transitions)} transition(s). "
                    "Select a clip to inspect its specific parameters."
                )
            return None
        if low.startswith("/pauses"):
            txt = "Check clip audio for long pauses without deleting anything automatically"
        elif low.startswith("/captions"):
            txt = "Add professional animated captions"
        elif low.startswith("/grade"):
            txt = "Make this clip warmer and more cinematic"
        return self.submit_instruction(
            txt or "Review the attached context file(s) and suggest edits.",
            model_override=model_override,
            thinking_level=thinking_level,
            attachments=attachments,
            include_frame_context=include_frame_context,
        )

    def _append_local_info(self, text: str) -> None:
        if self._model is not None:
            self._model.append_assistant_turn(
                AssistantTurn(role="assistant", text=text, status="INFO", source_mode="LOCAL_COMMAND")
            )
        self._render_conversation()

    def _on_send(self) -> None:
        txt = self.prompt_input.toPlainText().strip()
        if txt:
            self.prompt_input.clear()
            self._handle_prompt_or_command(txt)

    def submit_instruction(
        self,
        instruction: str,
        *,
        revise_previous: bool = False,
        model_override: Optional[str] = None,
        thinking_level: Optional[str] = None,
        attachments: Optional[list[str]] = None,
        include_frame_context: Optional[bool] = None,
    ) -> Optional[str]:
        if self._active_project is None:
            self._set_director_state("Error", "danger", "Open or create a project before asking AI Director.")
            self.status_notice.emit("AI Director: no active project.")
            return None
        if not instruction.strip() and not attachments:
            return None
        if self._active_req_id is not None:
            self.status_notice.emit("AI Director is already running — wait or click Cancel first.")
            return None
        req_id = uuid.uuid4().hex[:10]
        self._active_req_id = req_id
        self._last_prompt_draft = instruction.strip()
        self._last_prompt_attachments = list(attachments or [])

        anchor_id = self._selected_item.item_id if self._selected_item else None
        anchor_kind = self._selected_item.kind if self._selected_item else None
        if self._model is not None:
            self._model.append_assistant_turn(
                AssistantTurn(role="user", text=instruction.strip(), target_kind=anchor_kind, target_clip_id=anchor_id, status="ASKED")
            )
        self._render_conversation()

        eff_model = model_override or self.prompt_bar.selected_model()
        eff_effort = thinking_level if thinking_level is not None else (self.prompt_bar.selected_effort() or None)
        eff_frame = self.frame_ctx_chk.isChecked() if include_frame_context is None else bool(include_frame_context)

        self.thinking_loader.start("Analyzing")
        self.prompt_bar.set_busy(True)
        self.suggest_btn.setEnabled(False)
        self._set_director_state("Analyzing", "info", "Inspecting project context & timeline...")
        self.cancel_btn.setVisible(True)

        snap = self._active_project.model_copy(deep=True)
        sel_keys = list(self._model.selected_keys) if self._model else []
        ph = self._model.playhead_sec if self._model else 0.0
        cat = str(self.category_combo.currentData() or "auto")
        prev_prop = self._pending_proposal if revise_previous else None

        worker = AIPlanWorker(
            req_id,
            instruction.strip(),
            snap,
            selected_keys=sel_keys,
            playhead_sec=ph,
            category_hint=cat,
            previous_proposal=prev_prop,
            include_frame_context=eff_frame,
            model_override=eff_model,
            thinking_level=eff_effort,
            attachments=self._last_prompt_attachments,
            client_factory=self._client_factory_override,
        )
        worker.signals.status.connect(self._on_plan_status)
        worker.signals.ready.connect(self._on_plan_ready)
        worker.signals.failed.connect(self._on_plan_failed)
        worker.signals.canceled.connect(self._on_plan_canceled)
        self._workers.submit_plan(worker)
        return req_id

    def _on_plan_status(self, req_id: str, stage: str) -> None:
        if req_id != self._active_req_id:
            return
        if "generating" in stage.lower():
            self._set_director_state("Generating suggestions", "info", stage)
        else:
            self._set_director_state("Analyzing", "info", stage)

    def _on_plan_ready(self, req_id: str, proposal: AIEditProposal) -> None:
        if req_id != self._active_req_id:
            return
        self._active_req_id = None
        self.thinking_loader.reset()
        self.prompt_bar.set_busy(False)
        self.suggest_btn.setEnabled(self._active_project is not None)
        self.cancel_btn.setVisible(False)
        self.refresh_safety_status()

        msg_parts = [proposal.explanation]
        if proposal.creative_notes:
            msg_parts.extend(proposal.creative_notes)
        if proposal.rejected_actions:
            msg_parts.append("Blocked/Rejected: " + "; ".join(proposal.rejected_actions))
        if proposal.advisory_notes:
            msg_parts.append("Notes: " + "; ".join(proposal.advisory_notes))

        if self._model is not None:
            self._model.append_assistant_turn(
                AssistantTurn(
                    role="assistant",
                    text=" | ".join(msg_parts),
                    target_kind="clip" if proposal.anchor_clip_id is not None else "project",
                    target_clip_id=proposal.anchor_clip_id,
                    status="PROPOSED" if proposal.actions else "INFO",
                    source_mode=proposal.source_mode,
                )
            )
        self._render_conversation()

        if proposal.actions:
            self._pending_proposal = proposal
            is_live = proposal.source_mode.startswith("GEMINI")
            self.prop_source_lbl.setText(
                f"{'GEMINI LIVE' if is_live else 'OFFLINE'} • {len(proposal.actions)} action(s)"
            )
            self.prop_source_lbl.setToolTip(f"Source mode: {proposal.source_mode}")
            update_badge(self.prop_source_lbl, self.prop_source_lbl.text(), "success" if is_live else "info")
            self.prop_preview_state.setText("Preview not rendered")
            self.prop_diff_box.setPlainText("\n".join(proposal.diff_lines) if proposal.diff_lines else proposal.explanation)
            self._set_proposal_layout_mode(True)
            self._set_director_state(
                "Waiting for approval",
                "info",
                f"{len(proposal.actions)} action(s) • {proposal.source_mode}",
            )
        else:
            self._pending_proposal = None
            self._set_proposal_layout_mode(False)
            self._set_director_state(
                "Completed",
                "success" if proposal.source_mode.startswith("GEMINI") else "warning",
                f"Done ({proposal.source_mode}).",
            )

    def _on_plan_failed(self, req_id: str, err: str) -> None:
        if req_id != self._active_req_id:
            return
        self._active_req_id = None
        self.thinking_loader.fail("Failed")
        self.prompt_bar.set_busy(False)
        self.suggest_btn.setEnabled(self._active_project is not None)
        # Preserve draft & attachments so user can retry immediately
        if self._last_prompt_draft or self._last_prompt_attachments:
            self.prompt_bar.restore_draft(self._last_prompt_draft, self._last_prompt_attachments)
        self._set_director_state("Error", "danger", f"AI error: {err}")
        self.status_notice.emit(f"AI Director error: {err}")
        self.cancel_btn.setVisible(False)

    def _on_plan_canceled(self, req_id: str) -> None:
        if req_id == self._active_req_id:
            self._active_req_id = None
            self.thinking_loader.reset()
            self.prompt_bar.set_busy(False)
            self.suggest_btn.setEnabled(self._active_project is not None)
            self._set_director_state("Ready" if self._active_project else "Offline mode", "warning", "Request canceled.")
            self.cancel_btn.setVisible(False)

    def _cancel_active_request(self) -> None:
        self._active_req_id = None
        self._workers.cancel_all()
        self.thinking_loader.reset()
        self.prompt_bar.set_busy(False)
        self.suggest_btn.setEnabled(self._active_project is not None)
        self._set_director_state("Ready" if self._active_project else "Offline mode", "warning", "Canceled.")
        self.cancel_btn.setVisible(False)

    # ---- Approval / Preview / Reject / Revise Controls ----
    def preview_pending_proposal(self) -> Optional[str]:
        if self._pending_proposal is None or self._model is None or self._model.project is None:
            return None
        if not self._model.project.clips:
            self.prop_preview_state.setText("Add clips to preview")
            return None
        req_id = f"prev_{uuid.uuid4().hex[:8]}"
        preview_base = self._model.build_preview_project_copy(prefer_proxies=True)
        self.prop_preview_state.setText("Rendering preview...")
        self.preview_prop_btn.set_loading("Rendering")

        worker = self._workers.submit_proposal_preview(req_id, preview_base, self._pending_proposal)
        if worker is None:
            self.preview_prop_btn.reset_state()
            self.prop_preview_state.setText("No visual diff to render")
            return None
        worker.signals.ready.connect(self._on_prop_preview_ready)
        worker.signals.failed.connect(self._on_prop_preview_failed)
        return req_id

    def _on_prop_preview_ready(self, _req_id: str, video_path: str) -> None:
        self.preview_prop_btn.set_success("Ready")
        self.prop_preview_state.setText("Preview ready in Monitor")
        seek_t = self._model.playhead_sec if self._model else 0.0
        self.proposal_preview_ready.emit(video_path, seek_t)
        self.status_notice.emit(f"AI proposal preview ready: {Path(video_path).name}")

    def _on_prop_preview_failed(self, _req_id: str, err: str) -> None:
        self.preview_prop_btn.set_error("Failed", auto_reset_ms=2500)
        self.prop_preview_state.setText(f"Preview error: {err}")

    def approve_pending_proposal(self) -> bool:
        if self._pending_proposal is None or self._model is None:
            return False
        prop = self._pending_proposal
        ok, notes = self._model.apply_ai_actions(f"AI: {prop.user_instruction[:36]}", prop.actions)
        self._pending_proposal = None
        self._set_proposal_layout_mode(False)
        status_note = f"Approved & applied {len(prop.actions)} AI action(s)."
        if notes:
            status_note += " " + " ".join(notes)
        self._model.append_assistant_turn(
            AssistantTurn(role="assistant", text=status_note, target_clip_id=prop.anchor_clip_id, status="APPROVED", source_mode=prop.source_mode)
        )
        self._render_conversation()
        if ok:
            self._set_director_state("Completed", "success", f"Applied {len(prop.actions)} action(s) (Ctrl+Z to undo).")
            self.proposal_applied.emit(prop.user_instruction)
        else:
            self._set_director_state("Error", "danger", status_note)
        self.status_notice.emit(status_note)
        return ok

    def reject_pending_proposal(self) -> None:
        if self._pending_proposal is None:
            return
        prop = self._pending_proposal
        self._pending_proposal = None
        self._set_proposal_layout_mode(False)
        if self._model is not None:
            self._model.append_assistant_turn(
                AssistantTurn(role="assistant", text="Proposal rejected cleanly; project left unchanged.", target_clip_id=prop.anchor_clip_id, status="REJECTED", source_mode=prop.source_mode)
            )
        self._render_conversation()
        self._set_director_state("Ready" if self._active_project else "Offline mode", "warning", "Proposal rejected (timeline untouched).")
        self.status_notice.emit("AI proposal rejected (timeline untouched).")

    def _prompt_revise_proposal(self) -> None:
        if self._pending_proposal is None:
            return
        fb, ok = QInputDialog.getText(
            self,
            "Revise AI Proposal",
            "How should the AI adjust this proposal?",
            text="Reduce warmth slightly",
        )
        if ok and fb.strip():
            self.submit_instruction(fb.strip(), revise_previous=True)

    def clear_conversation(self) -> None:
        self._pending_proposal = None
        self._set_proposal_layout_mode(False)
        if self._model is not None:
            self._model.clear_assistant_history()
        self._render_conversation()

    def shutdown_workers(self) -> None:
        if hasattr(self, "prompt_bar"):
            self.prompt_bar.shutdown()
        self._workers.cancel_all()
        self._workers.wait_for_done(5000)
