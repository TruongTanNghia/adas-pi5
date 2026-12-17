"""Nạp cấu hình YAML, trộn với giá trị mặc định.

Toàn bộ tham số nằm trong config.yaml; file này chỉ giữ giá trị mặc định
để chương trình vẫn chạy được khi config.yaml thiếu khoá.
"""
from __future__ import annotations

import copy
import os
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parent.parent

DEFAULTS: dict[str, Any] = {
    "camera": {
        "source": "auto",          # auto | picamera2 | rpicam | usb | <đường dẫn video>
        "device": 0,               # chỉ số webcam USB
        "width": 1280,
        "height": 720,
        "fps": 30,
        "hflip": False,
        "vflip": False,
        "full_fov": True,          # Pi Camera: chọn chế độ đọc toàn khung cảm biến (không cắt góc nhìn)
        "hfov_deg": "auto",        # auto = tính từ cảm biến dò được (Module 2/3/3 Wide); không rõ -> 66
        "vfov_deg": "auto",        # auto = tính từ cảm biến dò được; không rõ -> 41
        "file_realtime": True,     # video file: phát theo thời gian thực (giống camera)
        "loop_file": True,
    },
    "models": {
        "objects": {
            "path": "models/yolo26n_ncnn_model",
            "imgsz": 416,
            "conf": 0.35,
            "iou": 0.5,
            "skip_on_sign_frames": False,   # True: lượt chạy model biển thì bỏ model này (máy chậm)
            "int8": False,              # dùng bản lượng tử hoá <tên>_int8_ncnn_model nếu có (Pi 4 bật sẵn)
        },
        "signs": {
            "enabled": True,
            "path": "models/signs_ncnn_model",
            "imgsz": 640,
            "conf": 0.5,
            "iou": 0.5,
            "every_n_frames": 2,
            "roi": [0.35, 0.0, 1.0, 0.75],   # x1,y1,x2,y2 (tỉ lệ khung hình) - nửa phải/phía trên
            "confirm_hits": 3,
            "confirm_window": 5,
            "instant_conf": None,       # độ tin cậy đủ để xác nhận ngay sau 1 lần thấy (None = tắt)
            "int8": False,              # dùng bản INT8 nếu có (Pi 4 bật sẵn; tắt/bật theo máy: tools/benchmark.py --int8 --apply)
            "hold_s": 6.0,
            "repeat_s": 30.0,
            "speak_unknown": False,
            # biển 10 / 20 km/h hiếm trên đường ô tô, nhận nhầm thì báo quá tốc độ liên tục -> cần chắc chắn hơn
            "low_speed_kmh": 30,
            "low_speed_min_conf": 0.8,
            "catalog": "data/signs_vi.yaml",
            # So với hình biển chuẩn QCVN (adas/sign_match.py): biển rõ, gần, in giấy / trên màn hình
            "match": True,
            "templates": "data/sign_templates.npz",
            "match_fps": 4,
            "box_hold_s": 1.5,          # giữ khung + tên biển trên video
        },
        # Model NCNN chạy bằng ncnn (Pi OS 32-bit): ncnn giữ GIL suốt lúc suy luận -> chạy ở tiến trình riêng
        # để giao diện, giọng nói, GPS không bị đứng theo từng nhịp (auto = bật trên Linux)
        "ncnn_process": "auto",
        "ncnn_threads": "auto",     # auto = số lõi - 1 (chừa 1 lõi cho trình duyệt, âm thanh)
    },
    "speed_limit": {
        "vehicle": "car",               # car | motorbike | heavy | trailer | moped (xem data/speed_rules_vn.yaml)
        "road_type": "undivided",       # undivided = đường hai chiều | divided = đường đôi / 1 chiều >= 2 làn
        "start_in_residential": True,   # trạng thái ban đầu khi chưa gặp R.420/R.421
        "rules": "data/speed_rules_vn.yaml",
        "camera_fresh_m": 150.0,        # biển camera thắng điểm CSDL trong phạm vi này
        "max_hold_m": 3000.0,           # giữ giới hạn biển tối đa bấy nhiêu mét
        "turn_reset_deg": 60.0,         # rẽ >= 60° trong 50 m -> coi là sang đường khác, bỏ giới hạn biển
        "turn_window_m": 50.0,
    },
    "road_alerts": {
        "db": "data/points.db",
        "demo_db": "cache/demo_points.db",
        "demo_points": "data/demo_points.geojson",
        "hz": 5,
        "radius_m": 500.0,              # truy vấn điểm phía trước trong bán kính
        "half_angle_deg": 30.0,         # hành lang ±30° quanh hướng đi
        "heading_tol_deg": 45.0,        # hướng áp dụng của điểm lệch hướng xe tối đa
        "announce_m": [500, 200],       # mốc đọc cảnh báo
        "min_gap_m": 120.0,             # lần đầu thấy đã gần mốc kế tiếp -> bỏ mốc đó
        "cluster_m": 60.0,              # các điểm cách nhau < 60 m đọc chung một câu
        "pass_radius_m": 15.0,          # coi là đã đi qua điểm khi gần hơn
        "pass_along_m": 3.0,            # ...hoặc điểm đã ở ngang/sau xe
        "pass_cross_m": 30.0,           #    và lệch ngang không quá
        "lost_s": 3.0,
        "min_confidence": 0.0,
        "min_heading_speed_kmh": 4.0,   # dưới tốc độ này hướng GPS không tin cậy
        "remember_zone": True,
        "announce_types": ["speed_limit", "speed_end", "speed_camera", "traffic_camera", "prohibitory",
                           "mandatory", "warning", "school", "black_spot", "residential_start",
                           "residential_end", "railway", "toll"],
        "learn": {
            "enabled": True,
            "merge_radius_m": 30.0,     # gộp các lần thấy cùng biển trong bán kính 30 m
            "heading_tol_deg": 45.0,
            "min_speed_kmh": 5.0,       # cần đang chạy để có hướng đi
            "max_hdop": 5.0,
            "sign_size_m": 0.7,         # đường kính biển tròn (QCVN: 70 cm) – để ước lượng khoảng cách
            "same_pass_m": 150.0,       # trong cùng một lần đi qua chỉ tính một lần thấy
            "min_confirmations_to_warn": 1,
        },
    },
    "risk": {
        "enabled": True,                # cảnh báo vật cản phía trước (người đi bộ, xe…)
        "watch": ["pedestrian"],        # nhóm được cảnh báo: pedestrian | two_wheeler | vehicle | animal
        "ego_zone": [[0.15, 1.0], [0.44, 0.55], [0.56, 0.55], [0.85, 1.0]],
        "in_path_overlap": 0.3,
        "ttc_warn_s": 3.0,
        "ttc_danger_s": 1.6,
        "min_warn_dist_m": 12.0,
        "min_danger_dist_m": 5.0,
        "headway_s": 2.0,
        "side_caution_m": 8.0,
        "min_active_speed_kmh": 5.0,
        "distance_scale": 1.0,
        "min_box_px": 12,
        "groups": {
            "person": "pedestrian",
            "bicycle": "two_wheeler",
            "motorcycle": "two_wheeler",
            "car": "vehicle",
            "bus": "vehicle",
            "truck": "vehicle",
            "train": "vehicle",
            "dog": "animal", "cat": "animal", "horse": "animal", "sheep": "animal",
            "cow": "animal", "elephant": "animal", "bear": "animal", "zebra": "animal",
            "giraffe": "animal",
        },
        "real_height_m": {
            "person": 1.65, "bicycle": 1.05, "motorcycle": 1.15, "car": 1.5, "bus": 3.2,
            "truck": 3.0, "train": 3.8, "dog": 0.6, "cat": 0.3, "horse": 1.6, "sheep": 0.9,
            "cow": 1.4, "elephant": 2.8, "bear": 1.2, "zebra": 1.4, "giraffe": 4.5,
        },
        "real_width_m": {"car": 1.8, "bus": 2.5, "truck": 2.5, "train": 3.0},
    },
    "traffic_light": {
        "enabled": True,
        "min_height_frac": 0.025,
        "center_band": [0.15, 0.85],
        "confirm_frames": 3,
        # OpenCV (adas/light_cv.py): đọc màu đèn mọi khung trong khung bao model AI vừa thấy; chưa có thì
        # tự tìm đốm sáng tròn trong vỏ đèn tối, phải lặp lại cùng chỗ `persist` khung mới nhận.
        # Cảnh tối (độ sáng trung vị < night_v) thì không tự tìm (đèn hậu, chữ neon dễ nhầm), chỉ dùng khung model
        "opencv": {"enabled": True, "standalone": True, "roi": [0.0, 0.0, 1.0, 0.5],
                   "min_score": 0.6, "persist": 3, "hold_s": 2.5,
                   "night_v": 50, "night_standalone": False},
    },
    "gps": {
        "source": "serial",         # serial | sim | none
        "port": "auto",             # auto: USB -> UART chân 8/10 (Pi 5: ttyAMA0, Pi 4: serial0)
        "baud": 9600,               # baud thử đầu tiên (u-blox mặc định 9600); tự dò 9600/38400/115200
        "ublox": {
            "enabled": True,        # cấu hình module u-blox (NEO-6M/7M/M8N) mỗi lần khởi động
            "rate_hz": 5,           # số lần cập nhật vị trí mỗi giây (mặc định module: 1)
            "baud": 38400,          # đổi baud cho đủ băng thông ở 5 Hz
            "automotive": True,     # chế độ động học "ô tô": vị trí/hướng mượt hơn khi chạy xe
        },
        "sim_start": [10.77985, 106.69900],
        "sim_speed_kmh": 35.0,
        "sim_noise_m": 0.0,
    },
    "navigation": {
        "provider": "auto",         # auto: Google nếu có key, không thì OpenStreetMap | google | osm
        "osm": {                    # chỉ đường miễn phí, không cần key (adas/osm_nav.py)
            "router_url": "https://router.project-osrm.org",
            "profile": "driving",
            "geocoder_url": "https://nominatim.openstreetmap.org",
            "search_radius_km": 30,     # tìm địa điểm quanh vị trí xe trước, rồi mới tìm cả nước
            "tiles_url": "https://tile.openstreetmap.org/{z}/{x}/{y}.png",
            # Pi tải hộ ô bản đồ và lưu trên thẻ nhớ (adas/tile_cache.py): mạng chập chờn vẫn đủ bản đồ,
            # đường đã đi qua thì mất mạng vẫn hiện
            "tile_cache": {"enabled": True, "dir": "data/tile_cache", "max_mb": 300, "max_age_days": 30},
        },
        "routes_api_key": "",       # hoặc biến môi trường GOOGLE_ROUTES_API_KEY
        "maps_js_key": "",          # hoặc biến môi trường GOOGLE_MAPS_JS_KEY
        "map_id": "DEMO_MAP_ID",
        "travel_mode": "DRIVE",     # DRIVE | TWO_WHEELER
        "routing_preference": "TRAFFIC_AWARE",
        "language": "vi",
        "region": "vn",
        "announce_m": [800, 300, 100],
        "now_m": 30,
        "arrive_m": 25,
        "offroute_m": 45,
        "offroute_fixes": 3,
        "reroute_cooldown_s": 20,
        "demo_route": "data/demo_route.json",
        "favorites": [],
    },
    "voice": {
        "engine": "auto",           # auto (piper -> pack -> espeak) | piper | pack | espeak | none
        "voice_pack": "models/voices/vi_pack.zip",   # giọng Piper đọc sẵn cho Pi OS 32-bit
        "piper_model": "models/voices/vi_VN-vais1000-medium.onnx",
        "length_scale": 1.0,
        "volume": 1.0,
        "espeak_voice": "vi",
        "espeak_speed": 150,
        "player": "auto",           # auto: pw-play (PipeWire) -> paplay -> aplay; hoặc tự ghi lệnh
        "cache_dir": "cache/tts",
        "beep": True,
    },
    "alerts": {
        "danger_cooldown_s": 3.0,
        "warn_cooldown_s": 7.0,
        "red_light_cooldown_s": 12.0,
        "red_light_min_speed_kmh": 10.0,
        "overspeed": {
            "show_kmh": 1.0,            # vượt 1–5 km/h: chỉ hiện chữ
            "voice_kmh": 5.0,           # vượt > 5 km/h: đọc cảnh báo
            "beep_kmh": 10.0,           # vượt > 10 km/h: beep + đọc
            "hysteresis_kmh": 1.0,
            "hold_s": 1.5,
            "voice_cooldown_s": 20.0,
            "beep_cooldown_s": 8.0,
        },
    },
    "web": {
        "enabled": True,
        "host": "0.0.0.0",
        "port": 8000,
        "stream_width": 960,
        "stream_fps": 15,
        "jpeg_quality": 70,
        "ws_hz": 5,
        "smooth_stream": True,      # video theo stream_fps, không chờ nhận diện xong từng khung
    },
    "board": "auto",                # auto | pi5 | pi4 | other – chọn khối profiles.<board> áp thêm
    "profiles": {
        "pi4": {                    # Raspberry Pi 4: CPU chậm hơn Pi 5 khoảng 2–3 lần
            "models": {
                # lượt chạy model biển thì bỏ model người/đèn (trừ khi vừa thấy người phía trước)
                # int8: bản INT8 (models/*_int8_ncnn_model) – nhẹ hơn, độ chính xác gần như bản gốc; lỗi thì tự về bản gốc
                "objects": {"path": "models/yolo26n_320_ncnn_model", "imgsz": 320, "skip_on_sign_frames": True,
                            "int8": True},
                # ~2 s mới có 1 lần suy luận biển -> xác nhận 2 trong 3 lần, hoặc 1 lần nếu model rất chắc
                "signs": {"path": "models/signs_512x352_ncnn_model", "imgsz": 512, "every_n_frames": 2,
                          "conf": 0.4, "confirm_hits": 2, "confirm_window": 3, "instant_conf": 0.85,
                          "busy_every_n_frames": 3,   # đang có người phía trước: model người được chạy dày hơn
                          "match_fps": 3, "box_hold_s": 3.0, "int8": True},
            },
            "web": {"stream_width": 800, "stream_fps": 10, "jpeg_quality": 65},
        },
    },
}


def detect_board(model_file: str = "/proc/device-tree/model") -> str:
    """'pi5' | 'pi4' | 'pi' (Pi khác) | 'other' (PC)."""
    try:
        with open(model_file, "rb") as f:
            model = f.read().decode("ascii", errors="ignore").replace("\x00", "")
    except OSError:
        return "other"
    if "Raspberry Pi 5" in model or "Compute Module 5" in model or "Raspberry Pi 500" in model:
        return "pi5"
    if "Raspberry Pi 4" in model or "Compute Module 4" in model or "Raspberry Pi 400" in model:
        return "pi4"
    return "pi" if "Raspberry Pi" in model else "other"


def deep_merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (override or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            # "groups"/"real_height_m"... cho phép người dùng ghi đè cả bảng
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def resolve_path(p: str | os.PathLike | None) -> Path | None:
    """Đường dẫn tương đối được tính từ thư mục gốc dự án."""
    if p is None or p == "":
        return None
    p = Path(os.path.expanduser(str(p)))
    return p if p.is_absolute() else (ROOT / p)


def int8_variant(path: str) -> str:
    """models/x_ncnn_model -> models/x_int8_ncnn_model (bản tools/quantize_ncnn.py tạo ra)."""
    p = str(path).rstrip("/\\")
    return p[:-len("_ncnn_model")] + "_int8_ncnn_model" if p.endswith("_ncnn_model") else p


def local_config_path(cfg_path: Path | None) -> Path | None:
    """config.local.yaml cạnh config.yaml: chỉnh riêng từng máy, không nằm trong git nên git pull không đụng tới."""
    return cfg_path.with_name("config.local.yaml") if cfg_path else None


def _read_yaml(p: Path | None) -> dict:
    if p and p.exists():
        with open(p, "r", encoding="utf-8") as f:
            return yaml.safe_load(f) or {}
    return {}


def load_config(path: str | os.PathLike | None = None) -> dict:
    cfg_path = resolve_path(path or "config.yaml")
    user = _read_yaml(cfg_path)
    local = _read_yaml(local_config_path(cfg_path)) if path is None or Path(str(path)).name == "config.yaml" else {}
    cfg = deep_merge(deep_merge(DEFAULTS, user), local)

    # cấu hình riêng theo loại máy (config.yaml -> profiles.pi4 ...) áp lên trên cùng
    board = str(cfg.get("board") or "auto")
    if board == "auto":
        board = detect_board()
    cfg["_board"] = board
    prof = (cfg.get("profiles") or {}).get(board)
    if prof:
        cfg = deep_merge(cfg, prof)
    if local:                                   # chỉnh riêng của máy này đứng trên cả hồ sơ loại máy
        cfg = deep_merge(cfg, local)
    for k in ("objects", "signs"):              # bản INT8: chỉ đổi khi đã có thư mục model
        m = (cfg.get("models") or {}).get(k) or {}
        q = int8_variant(m.get("path") or "") if m.get("int8") else ""
        if q and q != m.get("path") and resolve_path(q) and (resolve_path(q) / "model.ncnn.param").exists():
            m["path"] = q

    nav = cfg["navigation"]
    nav["routes_api_key"] = os.environ.get("GOOGLE_ROUTES_API_KEY", nav.get("routes_api_key") or "")
    nav["maps_js_key"] = os.environ.get("GOOGLE_MAPS_JS_KEY", nav.get("maps_js_key") or "")
    # Một key dùng chung cho cả hai nếu chỉ khai báo một
    if not nav["maps_js_key"]:
        nav["maps_js_key"] = nav["routes_api_key"]
    if not nav["routes_api_key"]:
        nav["routes_api_key"] = nav["maps_js_key"]
    cfg["_config_path"] = str(cfg_path) if cfg_path else None
    return cfg
