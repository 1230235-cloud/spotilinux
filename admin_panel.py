#!/usr/bin/env python3
"""
Panel de Administración de MaoMusic (exclusivo para cuentas con role='admin').
Permite:
  1. Ver cuentas registradas, conteo de usuarios y actividad reciente, y eliminar cuentas.
  2. Inspeccionar y eliminar canciones de Google Drive y de la base de datos.
  3. Crear playlists y subirlas directamente a la nube.
  4. Auditar, previsualizar, verificar, cambiar o reemplazar los videos asociados a cada audio.
"""

from __future__ import annotations

import datetime
import re
import subprocess
import tempfile
import time
import uuid
from pathlib import Path
from typing import Optional

from PyQt6.QtCore import Qt, QThread, QUrl, pyqtSignal
from PyQt6.QtMultimedia import QAudioOutput, QMediaPlayer
from PyQt6.QtMultimediaWidgets import QVideoWidget
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QSplitter,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from binaries import resolve_binary
from gdrive_sync import (
    GoogleDriveConfig,
    admin_delete_account_cloud,
    admin_delete_track_cloud,
    admin_fetch_overview,
    admin_publish_cloud_playlist_cloud,
    admin_set_track_video_cloud,
    admin_upload_video_file,
    normalize_track_key,
)
from storage import LibraryStore, Playlist


class _AdminOverviewWorker(QThread):
    finished_overview = pyqtSignal(dict)
    failed = pyqtSignal(str)

    def __init__(self, config: GoogleDriveConfig, accounts_db_path: Path, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.config = config
        self.accounts_db_path = accounts_db_path

    def run(self) -> None:
        try:
            data = admin_fetch_overview(self.config, self.accounts_db_path)
            self.finished_overview.emit(data)
        except Exception as exc:
            self.failed.emit(str(exc))


class _AdminActionWorker(QThread):
    finished_action = pyqtSignal(bool, str, object)

    def __init__(self, fn, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._fn = fn

    def run(self) -> None:
        try:
            res = self._fn()
            if isinstance(res, tuple) and len(res) == 3:
                self.finished_action.emit(bool(res[0]), str(res[1]), res[2])
            elif isinstance(res, tuple) and len(res) == 2:
                self.finished_action.emit(bool(res[0]), str(res[1]), None)
            else:
                self.finished_action.emit(True, "Operación completada.", res)
        except Exception as exc:
            self.finished_action.emit(False, str(exc), None)


def _format_ts(ts_val) -> str:
    try:
        v = float(ts_val or 0)
        if v <= 0:
            return "—"
        if v > 1e11:
            v = v / 1000.0
        return datetime.datetime.fromtimestamp(v).strftime("%Y-%m-%d %H:%M")
    except Exception:
        return "—"


def _format_size(size_bytes) -> str:
    try:
        b = float(size_bytes or 0)
        if b <= 0:
            return "—"
        return f"{b / (1024 * 1024):.1f} MB"
    except Exception:
        return "—"


class AdminPanelDialog(QDialog):
    """Ventana completa de administración para cuentas con privilegios de Administrador."""

    data_mutated = pyqtSignal()  # Emitida cuando el admin borra canciones, publica playlists o cambia videos

    def __init__(self, store: LibraryStore, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.store = store
        self.setWindowTitle("Panel de Administración — MaoMusic")
        self.resize(1120, 720)
        self.setMinimumSize(920, 600)

        self._overview: dict = {}
        self._music_files: list[dict] = []
        self._video_files: list[dict] = []
        self._track_video_map: dict[str, dict] = {}
        self._workers: list[QThread] = []

        self._setup_style()
        self._init_ui()
        self.refresh_overview()

    def _setup_style(self) -> None:
        self.setStyleSheet("""
            QDialog {
                background-color: #101014;
                color: #F4F4F5;
            }
            QLabel {
                color: #E4E4E7;
                font-size: 13px;
            }
            QLabel#AdminTitle {
                font-size: 18px;
                font-weight: 800;
                color: #FFFFFF;
            }
            QLabel#AdminStatus {
                font-size: 12px;
                color: #A1A1AA;
            }
            QFrame#KpiCard {
                background-color: #18181F;
                border: 1px solid #272732;
                border-radius: 10px;
                padding: 10px;
            }
            QLabel#KpiValue {
                font-size: 22px;
                font-weight: 800;
                color: #1ED760;
            }
            QLabel#KpiLabel {
                font-size: 11px;
                color: #A1A1AA;
                font-weight: 600;
            }
            QTabWidget::pane {
                border: 1px solid #272732;
                border-radius: 8px;
                background-color: #14141A;
            }
            QTabBar::tab {
                background-color: #18181F;
                color: #A1A1AA;
                padding: 8px 16px;
                border-top-left-radius: 6px;
                border-top-right-radius: 6px;
                margin-right: 4px;
                font-weight: 600;
            }
            QTabBar::tab:selected {
                background-color: #23232E;
                color: #1ED760;
                border-bottom: 2px solid #1ED760;
            }
            QLineEdit, QComboBox {
                background-color: #18181F;
                color: #FAFAFA;
                border: 1px solid #333340;
                border-radius: 6px;
                padding: 6px 10px;
                font-size: 12px;
            }
            QTableWidget, QListWidget {
                background-color: #16161D;
                color: #FAFAFA;
                gridline-color: #262630;
                border: 1px solid #272732;
                border-radius: 6px;
                selection-background-color: #24382C;
                selection-color: #FFFFFF;
                font-size: 12px;
            }
            QHeaderView::section {
                background-color: #121218;
                color: #A1A1AA;
                padding: 6px;
                border: none;
                border-bottom: 1px solid #272732;
                font-weight: 700;
            }
            QPushButton {
                background-color: #24242E;
                color: #E4E4E7;
                border: 1px solid #3A3A4A;
                border-radius: 6px;
                padding: 6px 12px;
                font-size: 12px;
                font-weight: 600;
            }
            QPushButton:hover {
                background-color: #323240;
                color: #FFFFFF;
            }
            QPushButton#BtnPrimary {
                background-color: #1ED760;
                color: #000000;
                border: none;
                font-weight: 700;
            }
            QPushButton#BtnPrimary:hover {
                background-color: #17B850;
            }
            QPushButton#BtnDanger {
                background-color: #7F1D1D;
                color: #FEE2E2;
                border: 1px solid #B91C1C;
            }
            QPushButton#BtnDanger:hover {
                background-color: #991B1B;
            }
        """)

    def _init_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 16)
        root.setSpacing(12)

        # Cabecera
        header = QHBoxLayout()
        title_box = QVBoxLayout()
        lbl_title = QLabel("🛡️ Panel de Control de Administrador")
        lbl_title.setObjectName("AdminTitle")
        admin_email = str(self.store.user_account.get("email") or "jr.lister.2005@gmail.com")
        self.lbl_status = QLabel(f"Sesión administrativa: {admin_email} · Cargando datos de Google Drive...")
        self.lbl_status.setObjectName("AdminStatus")
        title_box.addWidget(lbl_title)
        title_box.addWidget(self.lbl_status)
        header.addLayout(title_box, stretch=1)

        self.btn_refresh = QPushButton("🔄 Actualizar Datos")
        self.btn_refresh.clicked.connect(self.refresh_overview)
        header.addWidget(self.btn_refresh)
        root.addLayout(header)

        # Tarjetas KPI
        kpi_row = QHBoxLayout()
        self.kpi_users = self._make_kpi_card("Usuarios Registrados", "—")
        self.kpi_active = self._make_kpi_card("Activos (últimos 7d)", "—")
        self.kpi_tracks = self._make_kpi_card("Canciones en Drive", "—")
        self.kpi_videos = self._make_kpi_card("Videos en Drive", "—")
        for card, _lbl in (self.kpi_users, self.kpi_active, self.kpi_tracks, self.kpi_videos):
            kpi_row.addWidget(card)
        root.addLayout(kpi_row)

        # Pestañas principales
        self.tabs = QTabWidget(self)
        self.tabs.addTab(self._build_users_tab(), "👥 Usuarios y Cuentas")
        self.tabs.addTab(self._build_tracks_tab(), "🎵 Canciones en la Nube")
        self.tabs.addTab(self._build_playlists_tab(), "☁️ Playlists en la Nube")
        self.tabs.addTab(self._build_videos_tab(), "🎬 Videos de Canciones")
        root.addWidget(self.tabs, stretch=1)

    def _make_kpi_card(self, label: str, initial: str) -> tuple[QFrame, QLabel]:
        frame = QFrame(self)
        frame.setObjectName("KpiCard")
        lay = QVBoxLayout(frame)
        lay.setContentsMargins(12, 8, 12, 8)
        lay.setSpacing(2)
        val_lbl = QLabel(initial, frame)
        val_lbl.setObjectName("KpiValue")
        txt_lbl = QLabel(label, frame)
        txt_lbl.setObjectName("KpiLabel")
        lay.addWidget(val_lbl)
        lay.addWidget(txt_lbl)
        return frame, val_lbl

    # ------------------------------------------------------------------
    # Tab 1: Usuarios y Cuentas
    # ------------------------------------------------------------------
    def _build_users_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(12, 12, 12, 12)

        top = QHBoxLayout()
        self.txt_user_search = QLineEdit()
        self.txt_user_search.setPlaceholderText("Buscar por correo o nombre de usuario...")
        self.txt_user_search.textChanged.connect(self._render_users_table)
        top.addWidget(self.txt_user_search, stretch=1)

        self.btn_delete_user = QPushButton("🗑 Eliminar Cuenta Seleccionada")
        self.btn_delete_user.setObjectName("BtnDanger")
        self.btn_delete_user.clicked.connect(self._on_delete_selected_user)
        top.addWidget(self.btn_delete_user)
        lay.addLayout(top)

        self.tbl_users = QTableWidget(0, 6)
        self.tbl_users.setHorizontalHeaderLabels(["Correo", "Usuario", "Rol", "Playlists", "Favoritos", "Última actividad"])
        self.tbl_users.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.tbl_users.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.tbl_users.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.tbl_users.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.tbl_users.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.tbl_users.verticalHeader().setVisible(False)
        lay.addWidget(self.tbl_users)
        return w

    # ------------------------------------------------------------------
    # Tab 2: Canciones en la Nube
    # ------------------------------------------------------------------
    def _build_tracks_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(12, 12, 12, 12)

        top = QHBoxLayout()
        self.txt_track_search = QLineEdit()
        self.txt_track_search.setPlaceholderText("Filtrar canciones por nombre o ID de Drive...")
        self.txt_track_search.textChanged.connect(self._render_tracks_table)
        top.addWidget(self.txt_track_search, stretch=1)

        self.chk_delete_linked_video = QCheckBox("Eliminar también video asociado si existe")
        top.addWidget(self.chk_delete_linked_video)

        self.btn_delete_track = QPushButton("🗑 Eliminar Canción de la Nube")
        self.btn_delete_track.setObjectName("BtnDanger")
        self.btn_delete_track.clicked.connect(self._on_delete_selected_track)
        top.addWidget(self.btn_delete_track)
        lay.addLayout(top)

        self.tbl_tracks = QTableWidget(0, 4)
        self.tbl_tracks.setHorizontalHeaderLabels(["ID Canónico", "Archivo de Audio", "Tamaño", "Estado Video"])
        self.tbl_tracks.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.tbl_tracks.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.tbl_tracks.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.tbl_tracks.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.tbl_tracks.verticalHeader().setVisible(False)
        lay.addWidget(self.tbl_tracks)
        return w

    # ------------------------------------------------------------------
    # Tab 3: Playlists en la Nube
    # ------------------------------------------------------------------
    def _build_playlists_tab(self) -> QWidget:
        w = QWidget()
        lay = QHBoxLayout(w)
        lay.setContentsMargins(12, 12, 12, 12)
        lay.setSpacing(12)

        # Izquierda: crear nueva playlist en la nube
        left = QVBoxLayout()
        left.addWidget(QLabel("Crear / Publicar Playlist en la Nube"))

        self.txt_new_pl_name = QLineEdit()
        self.txt_new_pl_name.setPlaceholderText("Nombre de la Playlist en la Nube...")
        left.addWidget(self.txt_new_pl_name)

        self.txt_new_pl_desc = QLineEdit()
        self.txt_new_pl_desc.setPlaceholderText("Descripción (opcional)...")
        left.addWidget(self.txt_new_pl_desc)

        self.txt_pl_track_filter = QLineEdit()
        self.txt_pl_track_filter.setPlaceholderText("Filtrar canciones para agregar a la playlist...")
        self.txt_pl_track_filter.textChanged.connect(self._render_playlist_picker)
        left.addWidget(self.txt_pl_track_filter)

        self.lst_pl_tracks = QListWidget()
        self.lst_pl_tracks.setSelectionMode(QAbstractItemView.SelectionMode.MultiSelection)
        left.addWidget(self.lst_pl_tracks, stretch=1)

        self.btn_publish_pl = QPushButton("☁️ Crear y Subir Playlist a la Nube")
        self.btn_publish_pl.setObjectName("BtnPrimary")
        self.btn_publish_pl.clicked.connect(self._on_publish_cloud_playlist)
        left.addWidget(self.btn_publish_pl)

        # Derecha: playlists cloud existentes
        right = QVBoxLayout()
        right.addWidget(QLabel("Playlists en la Nube registradas"))
        self.lst_existing_cloud_pls = QListWidget()
        right.addWidget(self.lst_existing_cloud_pls, stretch=1)

        lay.addLayout(left, stretch=2)
        lay.addLayout(right, stretch=1)
        return w

    # ------------------------------------------------------------------
    # Tab 4: Videos de Canciones (Auditoría, Vista Previa y Reemplazo)
    # ------------------------------------------------------------------
    def _build_videos_tab(self) -> QWidget:
        w = QWidget()
        root_lay = QVBoxLayout(w)
        root_lay.setContentsMargins(12, 12, 12, 12)

        # Filtros
        top = QHBoxLayout()
        self.txt_vid_search = QLineEdit()
        self.txt_vid_search.setPlaceholderText("Buscar canción o video...")
        self.txt_vid_search.textChanged.connect(self._render_videos_table)
        top.addWidget(self.txt_vid_search, stretch=1)

        self.cmb_vid_filter = QComboBox()
        self.cmb_vid_filter.addItems(["Todos", "Verificados", "Heurístico (por nombre)", "Sin video", "Desactivados"])
        self.cmb_vid_filter.currentIndexChanged.connect(self._render_videos_table)
        top.addWidget(self.cmb_vid_filter)
        root_lay.addLayout(top)

        splitter = QSplitter(Qt.Orientation.Horizontal)

        # Tabla izquierda
        self.tbl_videos = QTableWidget(0, 4)
        self.tbl_videos.setHorizontalHeaderLabels(["ID Audio", "Canción", "Video Vinculado", "Estado"])
        self.tbl_videos.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.tbl_videos.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.tbl_videos.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.tbl_videos.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.tbl_videos.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.tbl_videos.verticalHeader().setVisible(False)
        self.tbl_videos.itemSelectionChanged.connect(self._on_video_row_selected)
        splitter.addWidget(self.tbl_videos)

        # Panel derecho: Vista previa y controles de cambio/verificación
        preview_box = QFrame()
        p_lay = QVBoxLayout(preview_box)
        p_lay.setContentsMargins(10, 4, 4, 4)

        self.lbl_vid_preview_title = QLabel("Selecciona una canción para verificar o cambiar su video")
        self.lbl_vid_preview_title.setWordWrap(True)
        p_lay.addWidget(self.lbl_vid_preview_title)

        self.video_widget = QVideoWidget()
        self.video_widget.setMinimumSize(320, 200)
        p_lay.addWidget(self.video_widget, stretch=1)

        self.preview_player = QMediaPlayer(self)
        self.preview_audio = QAudioOutput(self)
        self.preview_audio.setVolume(0.5)
        self.preview_player.setAudioOutput(self.preview_audio)
        self.preview_player.setVideoOutput(self.video_widget)

        ctrl_row = QHBoxLayout()
        self.btn_prev_play = QPushButton("▶ Previsualizar")
        self.btn_prev_play.clicked.connect(self._on_preview_video)
        self.btn_prev_stop = QPushButton("⏹ Detener")
        self.btn_prev_stop.clicked.connect(self.preview_player.stop)
        ctrl_row.addWidget(self.btn_prev_play)
        ctrl_row.addWidget(self.btn_prev_stop)
        p_lay.addLayout(ctrl_row)

        self.btn_vid_verify = QPushButton("✅ Marcar Video como Verificado")
        self.btn_vid_verify.setObjectName("BtnPrimary")
        self.btn_vid_verify.clicked.connect(self._on_verify_video)
        p_lay.addWidget(self.btn_vid_verify)

        self.btn_vid_pick_drive = QPushButton("🔗 Vincular con otro Video de Drive...")
        self.btn_vid_pick_drive.clicked.connect(self._on_pick_drive_video)
        p_lay.addWidget(self.btn_vid_pick_drive)

        self.btn_vid_upload_local = QPushButton("📁 Subir Nuevo .mp4 Local...")
        self.btn_vid_upload_local.clicked.connect(self._on_upload_local_video)
        p_lay.addWidget(self.btn_vid_upload_local)

        self.btn_vid_replace_yt = QPushButton("📺 Reemplazar desde YouTube (URL o búsqueda)...")
        self.btn_vid_replace_yt.clicked.connect(self._on_replace_video_from_youtube)
        p_lay.addWidget(self.btn_vid_replace_yt)

        self.btn_vid_unlink = QPushButton("🚫 Quitar / Desactivar Video")
        self.btn_vid_unlink.setObjectName("BtnDanger")
        self.btn_vid_unlink.clicked.connect(self._on_unlink_video)
        p_lay.addWidget(self.btn_vid_unlink)

        splitter.addWidget(preview_box)
        splitter.setSizes([640, 420])
        root_lay.addWidget(splitter, stretch=1)
        return w

    # ------------------------------------------------------------------
    # Carga y renderizado de datos
    # ------------------------------------------------------------------
    def _run_worker(self, worker: QThread) -> None:
        self._workers.append(worker)
        worker.finished.connect(lambda w=worker: self._workers.remove(w) if w in self._workers else None)
        worker.start()

    def refresh_overview(self) -> None:
        self.btn_refresh.setEnabled(False)
        self.lbl_status.setText("Sincronizando catálogo de cuentas, audios y videos desde Google Drive...")
        worker = _AdminOverviewWorker(self.store.gdrive_config, self.store.accounts_db_path, self)
        worker.finished_overview.connect(self._on_overview_ready)
        worker.failed.connect(self._on_overview_failed)
        self._run_worker(worker)

    def _on_overview_failed(self, err: str) -> None:
        self.btn_refresh.setEnabled(True)
        self.lbl_status.setText(f"Error cargando datos: {err}")

    def _on_overview_ready(self, data: dict) -> None:
        self.btn_refresh.setEnabled(True)
        self._overview = data
        self._music_files = list(data.get("music_files", []))
        self._video_files = list(data.get("video_files", []))
        self._track_video_map = dict(data.get("track_video_map", {}))
        self.store.track_video_map = dict(self._track_video_map)

        accounts = data.get("accounts", {})
        real_users = {k: v for k, v in accounts.items() if k != "global_playback_session" and isinstance(v, dict)}
        now_sec = time.time()
        active_7d = 0
        for acc in real_users.values():
            ts = float(acc.get("updated_at") or acc.get("updatedAt") or 0)
            if ts > 1e11:
                ts /= 1000.0
            if ts > 0 and (now_sec - ts) <= 7 * 86400:
                active_7d += 1

        self.kpi_users[1].setText(str(len(real_users)))
        self.kpi_active[1].setText(str(active_7d))
        self.kpi_tracks[1].setText(str(len(self._music_files)))
        self.kpi_videos[1].setText(str(len(self._video_files)))

        admin_email = str(self.store.user_account.get("email") or "jr.lister.2005@gmail.com")
        self.lbl_status.setText(f"Sesión administrativa: {admin_email} · Actualizado: {datetime.datetime.now().strftime('%H:%M:%S')}")

        self._render_users_table()
        self._render_tracks_table()
        self._render_playlist_picker()
        self._render_existing_cloud_playlists()
        self._render_videos_table()

    def _resolve_video_info(self, track_id: str, audio_name: str) -> tuple[str, str, str]:
        """Retorna (video_drive_id, video_name, status_code: verified|heuristic|none|disabled)."""
        explicit = self._track_video_map.get(track_id)
        if isinstance(explicit, dict):
            st = str(explicit.get("status") or "")
            if st == "none":
                return "", "— (Desactivado)", "disabled"
            vid = str(explicit.get("video_drive_id") or "")
            vname = str(explicit.get("video_name") or vid)
            if vid:
                return vid, vname, "verified" if st == "verified" else "heuristic"

        # Fallback heurístico por nombre normalizado
        ak = normalize_track_key(audio_name)
        if ak:
            for vf in self._video_files:
                vk = normalize_track_key(vf.get("name", ""))
                if vk and (vk == ak or vk in ak or ak in vk):
                    return str(vf.get("id", "")), str(vf.get("name", "")), "heuristic"
        return "", "— Sin video", "none"

    def _render_users_table(self) -> None:
        q = self.txt_user_search.text().strip().lower()
        accounts = self._overview.get("accounts", {})
        rows = []
        for email, acc in accounts.items():
            if email == "global_playback_session" or not isinstance(acc, dict):
                continue
            uname = str(acc.get("username") or "Sin nombre")
            if q and q not in email.lower() and q not in uname.lower():
                continue
            role = "ADMIN" if (acc.get("role") == "admin" or acc.get("is_admin") or email == "jr.lister.2005@gmail.com") else "Usuario"
            pls = len(acc.get("playlists") or [])
            likes = len(acc.get("liked_ids") or acc.get("likedIds") or [])
            ts = _format_ts(acc.get("updated_at") or acc.get("updatedAt"))
            rows.append((email, uname, role, str(pls), str(likes), ts))

        rows.sort(key=lambda r: (0 if r[2] == "ADMIN" else 1, r[0]))
        self.tbl_users.setRowCount(len(rows))
        for r_idx, row in enumerate(rows):
            for c_idx, val in enumerate(row):
                self.tbl_users.setItem(r_idx, c_idx, QTableWidgetItem(val))

    def _render_tracks_table(self) -> None:
        q = self.txt_track_search.text().strip().lower()
        filtered = []
        for f in self._music_files:
            fid = str(f.get("id") or "")
            tid = f"gd_{fid}"
            name = str(f.get("name") or fid)
            if q and q not in name.lower() and q not in tid.lower():
                continue
            _, _, st = self._resolve_video_info(tid, name)
            badge = {"verified": "✅ Verificado", "heuristic": "⚠️ Por nombre", "disabled": "🚫 Desactivado"}.get(st, "❌ Sin video")
            filtered.append((tid, name, _format_size(f.get("size")), badge, fid))

        self.tbl_tracks.setRowCount(len(filtered))
        for r_idx, (tid, name, sz, badge, fid) in enumerate(filtered):
            it_id = QTableWidgetItem(tid)
            it_id.setData(Qt.ItemDataRole.UserRole, fid)
            self.tbl_tracks.setItem(r_idx, 0, it_id)
            self.tbl_tracks.setItem(r_idx, 1, QTableWidgetItem(name))
            self.tbl_tracks.setItem(r_idx, 2, QTableWidgetItem(sz))
            self.tbl_tracks.setItem(r_idx, 3, QTableWidgetItem(badge))

    def _render_playlist_picker(self) -> None:
        q = self.txt_pl_track_filter.text().strip().lower()
        self.lst_pl_tracks.clear()
        for f in self._music_files:
            fid = str(f.get("id") or "")
            tid = f"gd_{fid}"
            name = str(f.get("name") or fid)
            if q and q not in name.lower():
                continue
            item = QListWidgetItem(f"{name}")
            item.setData(Qt.ItemDataRole.UserRole, {"id": tid, "name": name, "file_id": fid})
            self.lst_pl_tracks.addItem(item)

    def _render_existing_cloud_playlists(self) -> None:
        self.lst_existing_cloud_pls.clear()
        seen = set()
        for pl in self._overview.get("global_cloud_playlists", []):
            if isinstance(pl, dict):
                pid = pl.get("id", "")
                seen.add(pid)
                self.lst_existing_cloud_pls.addItem(f"🌐 {pl.get('name', 'Sin nombre')} ({len(pl.get('track_ids', []))} pistas)")
        for pl in self.store.playlists.values():
            if pl.is_cloud and pl.id not in seen:
                self.lst_existing_cloud_pls.addItem(f"☁️ {pl.name} ({len(pl.track_ids)} pistas)")

    def _render_videos_table(self) -> None:
        q = self.txt_vid_search.text().strip().lower()
        flt = self.cmb_vid_filter.currentText()
        rows = []
        for f in self._music_files:
            fid = str(f.get("id") or "")
            tid = f"gd_{fid}"
            name = str(f.get("name") or fid)
            vid, vname, st = self._resolve_video_info(tid, name)
            if flt == "Verificados" and st != "verified":
                continue
            if flt == "Heurístico (por nombre)" and st != "heuristic":
                continue
            if flt == "Sin video" and st != "none":
                continue
            if flt == "Desactivados" and st != "disabled":
                continue
            if q and q not in name.lower() and q not in vname.lower() and q not in tid.lower():
                continue
            st_label = {"verified": "✅ Verificado", "heuristic": "⚠️ Por nombre", "disabled": "🚫 Desactivado"}.get(st, "❌ Sin video")
            rows.append((tid, name, vname, st_label, vid))

        self.tbl_videos.setRowCount(len(rows))
        for r_idx, (tid, name, vname, st_label, vid) in enumerate(rows):
            it_id = QTableWidgetItem(tid)
            it_id.setData(Qt.ItemDataRole.UserRole, {"track_id": tid, "audio_name": name, "video_id": vid, "video_name": vname})
            self.tbl_videos.setItem(r_idx, 0, it_id)
            self.tbl_videos.setItem(r_idx, 1, QTableWidgetItem(name))
            self.tbl_videos.setItem(r_idx, 2, QTableWidgetItem(vname))
            self.tbl_videos.setItem(r_idx, 3, QTableWidgetItem(st_label))

    # ------------------------------------------------------------------
    # Acciones de Administrador
    # ------------------------------------------------------------------
    def _on_delete_selected_user(self) -> None:
        row = self.tbl_users.currentRow()
        if row < 0:
            QMessageBox.information(self, "Usuarios", "Selecciona una cuenta primero.")
            return
        email = self.tbl_users.item(row, 0).text().strip()
        if email.lower() == str(self.store.user_account.get("email") or "").strip().lower():
            QMessageBox.warning(self, "Protección Admin", "No podés eliminar tu propia cuenta de Administrador.")
            return
        ans = QMessageBox.question(
            self,
            "Confirmar Eliminación de Cuenta",
            f"¿Eliminar definitivamente la cuenta «{email}» de la base de datos?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if ans != QMessageBox.StandardButton.Yes:
            return

        self.lbl_status.setText(f"Eliminando cuenta {email}...")
        worker = _AdminActionWorker(
            lambda: admin_delete_account_cloud(
                self.store.gdrive_config,
                self.store.accounts_db_path,
                self.store.user_account,
                email,
            ),
            self,
        )
        worker.finished_action.connect(self._on_action_done)
        self._run_worker(worker)

    def _on_delete_selected_track(self) -> None:
        row = self.tbl_tracks.currentRow()
        if row < 0:
            QMessageBox.information(self, "Canciones", "Selecciona una canción de la tabla primero.")
            return
        tid = self.tbl_tracks.item(row, 0).text().strip()
        fid = str(self.tbl_tracks.item(row, 0).data(Qt.ItemDataRole.UserRole) or "")
        name = self.tbl_tracks.item(row, 1).text().strip()
        del_vid = self.chk_delete_linked_video.isChecked()
        vid_id, _, _ = self._resolve_video_info(tid, name)

        ans = QMessageBox.question(
            self,
            "Eliminar Canción de la Nube",
            f"¿Eliminar permanentemente «{name}» ({tid}) de Google Drive y de las playlists?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if ans != QMessageBox.StandardButton.Yes:
            return

        self.lbl_status.setText(f"Eliminando {name} de la nube...")

        def _do_delete():
            return admin_delete_track_cloud(
                self.store.gdrive_config,
                self.store.accounts_db_path,
                self.store.user_account,
                track_id=tid,
                file_id=fid,
                delete_video=del_vid,
                video_drive_id=vid_id,
            )

        def _after_delete(ok: bool, msg: str, _extra):
            if ok:
                for val in (tid, fid):
                    if val and val not in self.store.deleted_gdrive_ids:
                        self.store.deleted_gdrive_ids.append(val)
                self.store.tracks.pop(tid, None)
                for pl in self.store.playlists.values():
                    pl.track_ids = [x for x in pl.track_ids if x not in (tid, fid)]
                self.store.track_video_map.pop(tid, None)
                self.store.save()
                self.data_mutated.emit()
            self._on_action_done(ok, msg, _extra)

        worker = _AdminActionWorker(_do_delete, self)
        worker.finished_action.connect(_after_delete)
        self._run_worker(worker)

    def _on_publish_cloud_playlist(self) -> None:
        name = self.txt_new_pl_name.text().strip()
        desc = self.txt_new_pl_desc.text().strip() or "Playlist publicada por Administrador (en la Nube)"
        if not name:
            QMessageBox.warning(self, "Playlist", "Ingresa un nombre para la playlist.")
            return
        selected = self.lst_pl_tracks.selectedItems()
        if not selected:
            QMessageBox.warning(self, "Playlist", "Selecciona al menos una canción de la lista.")
            return

        track_ids = []
        snapshot = []
        for it in selected:
            info = it.data(Qt.ItemDataRole.UserRole) or {}
            tid = str(info.get("id") or "")
            if tid:
                track_ids.append(tid)
                snapshot.append({"id": tid, "title": str(info.get("name") or tid), "artist": "Google Drive Cloud", "album": name})

        pid = f"pl_admin_{uuid.uuid4().hex[:8]}"
        pl_dict = {
            "id": pid,
            "name": name,
            "description": desc,
            "track_ids": track_ids,
            "trackIds": track_ids,
            "tracks_snapshot": snapshot,
            "is_cloud": True,
            "isCloud": True,
            "created_at": time.time(),
        }

        self.lbl_status.setText(f"Subiendo playlist «{name}» a la nube...")

        def _after_pub(ok: bool, msg: str, _extra):
            if ok:
                pl = Playlist(id=pid, name=name, description=desc, track_ids=track_ids, is_cloud=True)
                self.store.playlists[pid] = pl
                self.store.save()
                self.txt_new_pl_name.clear()
                self.txt_new_pl_desc.clear()
                self.lst_pl_tracks.clearSelection()
                self.data_mutated.emit()
            self._on_action_done(ok, msg, _extra)

        worker = _AdminActionWorker(
            lambda: admin_publish_cloud_playlist_cloud(
                self.store.gdrive_config,
                self.store.accounts_db_path,
                self.store.user_account,
                pl_dict,
            ),
            self,
        )
        worker.finished_action.connect(_after_pub)
        self._run_worker(worker)

    def _current_video_row_data(self) -> Optional[dict]:
        row = self.tbl_videos.currentRow()
        if row < 0:
            return None
        it = self.tbl_videos.item(row, 0)
        return it.data(Qt.ItemDataRole.UserRole) if it else None

    def _on_video_row_selected(self) -> None:
        info = self._current_video_row_data()
        if not info:
            return
        self.lbl_vid_preview_title.setText(
            f"Audio: {info['audio_name']}\nVideo actual: {info['video_name']}"
        )

    def _on_preview_video(self) -> None:
        info = self._current_video_row_data()
        if not info or not info.get("video_id"):
            QMessageBox.information(self, "Vista previa", "Esta canción no tiene un video vinculado.")
            return
        vid = info["video_id"]
        stream_url = f"https://drive.usercontent.google.com/download?id={vid}&export=download&confirm=t"
        self.preview_player.setSource(QUrl(stream_url))
        self.preview_player.play()

    def _save_video_mapping(self, track_id: str, video_id: str, video_name: str, status: str, trash_prev: bool = False) -> None:
        self.lbl_status.setText(f"Guardando vínculo de video para {track_id}...")

        def _after_map(ok: bool, msg: str, _extra):
            if ok:
                self.store.track_video_map[track_id] = {
                    "video_drive_id": video_id,
                    "video_name": video_name,
                    "status": status,
                    "updated_at": time.time(),
                }
                self.store.save()
                self.data_mutated.emit()
            self._on_action_done(ok, msg, _extra)

        worker = _AdminActionWorker(
            lambda: admin_set_track_video_cloud(
                self.store.gdrive_config,
                self.store.accounts_db_path,
                self.store.user_account,
                track_id=track_id,
                video_drive_id=video_id,
                video_name=video_name,
                status=status,
                trash_previous_video=trash_prev,
            ),
            self,
        )
        worker.finished_action.connect(_after_map)
        self._run_worker(worker)

    def _on_verify_video(self) -> None:
        info = self._current_video_row_data()
        if not info or not info.get("video_id"):
            QMessageBox.information(self, "Videos", "Selecciona una canción que tenga un video para marcarlo como verificado.")
            return
        self._save_video_mapping(info["track_id"], info["video_id"], info["video_name"], status="verified")

    def _on_pick_drive_video(self) -> None:
        info = self._current_video_row_data()
        if not info:
            QMessageBox.information(self, "Videos", "Selecciona primero una canción en la tabla.")
            return
        if not self._video_files:
            QMessageBox.information(self, "Videos", "No se encontraron videos en la carpeta de Google Drive.")
            return
        labels = [f"{v.get('name', v.get('id'))}  [{v.get('id')}]" for v in self._video_files]
        chosen, ok = QInputDialog.getItem(self, "Vincular Video de Drive", "Elige el video correcto:", labels, 0, False)
        if not ok or not chosen:
            return
        idx = labels.index(chosen)
        vf = self._video_files[idx]
        self._save_video_mapping(info["track_id"], str(vf.get("id", "")), str(vf.get("name", "")), status="verified")

    def _on_upload_local_video(self) -> None:
        info = self._current_video_row_data()
        if not info:
            QMessageBox.information(self, "Videos", "Selecciona primero una canción en la tabla.")
            return
        fp, _ = QFileDialog.getOpenFileName(self, "Seleccionar video .mp4", "", "Videos (*.mp4 *.webm *.mkv)")
        if not fp:
            return
        vpath = Path(fp)
        stem = Path(info["audio_name"]).stem
        target_name = f"{stem}.mp4"
        self.lbl_status.setText(f"Subiendo {vpath.name} a Google Drive...")

        def _do_upload():
            ok_u, res_u = admin_upload_video_file(vpath, custom_filename=target_name)
            if not ok_u:
                return False, f"Error al subir video: {res_u.get('error', 'desconocido')}"
            new_vid = str(res_u.get("file_id", ""))
            new_vname = str(res_u.get("name", target_name))
            return admin_set_track_video_cloud(
                self.store.gdrive_config,
                self.store.accounts_db_path,
                self.store.user_account,
                track_id=info["track_id"],
                video_drive_id=new_vid,
                video_name=new_vname,
                status="verified",
                trash_previous_video=True,
            )

        worker = _AdminActionWorker(_do_upload, self)
        worker.finished_action.connect(self._on_action_done)
        self._run_worker(worker)

    def _on_replace_video_from_youtube(self) -> None:
        info = self._current_video_row_data()
        if not info:
            QMessageBox.information(self, "Videos", "Selecciona primero una canción en la tabla.")
            return
        yt_dlp = resolve_binary("yt-dlp")
        if not yt_dlp:
            QMessageBox.warning(self, "yt-dlp no encontrado", "Instala yt-dlp para descargar videos desde YouTube.")
            return
        query, ok = QInputDialog.getText(
            self,
            "Reemplazar Video desde YouTube",
            f"URL de YouTube o búsqueda para «{info['audio_name']}»:",
            text=Path(info["audio_name"]).stem,
        )
        if not ok or not query.strip():
            return

        self.lbl_status.setText(f"Descargando video de YouTube y subiendo a Drive para {info['audio_name']}...")

        def _do_yt_replace():
            with tempfile.TemporaryDirectory(prefix="maomusic_admin_vid_") as td:
                safe_stem = re.sub(r'[\\/*?:"<>|]', "_", Path(info["audio_name"]).stem).strip() or "video"
                out_mp4 = Path(td) / f"{safe_stem}.mp4"
                target_q = query.strip()
                if not target_q.startswith(("http://", "https://")):
                    target_q = f"ytsearch1:{target_q}"
                cmd = [
                    yt_dlp,
                    "--no-playlist",
                    "-f", "bestvideo[height<=720][ext=mp4]+bestaudio[ext=m4a]/best[ext=mp4]/best",
                    "--merge-output-format", "mp4",
                    "-o", str(out_mp4),
                    target_q,
                ]
                proc = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
                if proc.returncode != 0 or not out_mp4.exists():
                    return False, f"No se pudo descargar el video: {(proc.stderr or '')[-200:]}"
                ok_u, res_u = admin_upload_video_file(out_mp4, custom_filename=f"{safe_stem}.mp4")
                if not ok_u:
                    return False, f"Error subiendo video a Drive: {res_u.get('error', 'desconocido')}"
                return admin_set_track_video_cloud(
                    self.store.gdrive_config,
                    self.store.accounts_db_path,
                    self.store.user_account,
                    track_id=info["track_id"],
                    video_drive_id=str(res_u.get("file_id", "")),
                    video_name=str(res_u.get("name", f"{safe_stem}.mp4")),
                    status="verified",
                    trash_previous_video=True,
                )

        worker = _AdminActionWorker(_do_yt_replace, self)
        worker.finished_action.connect(self._on_action_done)
        self._run_worker(worker)

    def _on_unlink_video(self) -> None:
        info = self._current_video_row_data()
        if not info:
            return
        self._save_video_mapping(info["track_id"], "", "", status="none")

    def _on_action_done(self, ok: bool, msg: str, _extra) -> None:
        if ok:
            self.lbl_status.setText(f"✔ {msg}")
            self.refresh_overview()
        else:
            self.lbl_status.setText(f"❌ {msg}")
            QMessageBox.warning(self, "Panel de Administración", msg)

    def closeEvent(self, event) -> None:
        try:
            self.preview_player.stop()
        except Exception:
            pass
        super().closeEvent(event)
