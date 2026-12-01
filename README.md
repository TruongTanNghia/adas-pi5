# 🚗 Thiết bị hỗ trợ tài xế (ADAS) trên Raspberry Pi 5

Thiết bị gắn trên xe dùng **thị giác máy tính** và **GPS** để:

| Chức năng | Cách làm |
|---|---|
| **Phát hiện người, xe, động vật phía trước** + cảnh báo va chạm | YOLO26n (NCNN) → bám đối tượng (IoU tracker) → ước lượng **khoảng cách** (mô hình camera lỗ kim) và **thời gian va chạm TTC** (tốc độ phình của khung bao) → chỉ cảnh báo vật nằm **trong làn xe phía trước** |
| **Nhận diện biển báo** Việt Nam (QCVN 41:2019) | Model YOLO riêng chạy trên vùng nửa phải/phía trên khung hình, xác nhận qua nhiều khung → đọc tên biển, **nhớ tốc độ tối đa** và **cảnh báo quá tốc độ** theo GPS |
| **Đèn giao thông** | Phát hiện bằng COCO + phân loại màu HSV → "Đèn đỏ phía trước", "Đèn xanh, có thể đi" |
| **Chỉ đường Google Maps** | Google **Routes API** (hướng dẫn tiếng Việt, hỗ trợ ô tô / xe máy) + **Maps JavaScript API** hiển thị bản đồ; đọc "Sau 300 mét, rẽ phải vào Lê Lợi", tự tính lại khi đi lệch |
| **Giọng nói tiếng Việt offline** | Piper TTS (giọng `vi_VN-vais1000-medium`), dự phòng espeak-ng; cảnh báo nguy hiểm được ưu tiên cắt ngang |
| **Màn hình** | Dashboard React chạy toàn màn hình (Chromium kiosk) – xem được cả trên điện thoại cùng Wi-Fi |

```
 Camera ──► LatestFrameCamera ──► YOLO26n (người/xe/động vật/đèn) ──► Tracker ──► Risk (khoảng cách, TTC, làn)
   │                         └──► YOLO biển báo (ROI)  ──► SignTracker (xác nhận, tốc độ tối đa)
   │                                                                         │
 GPS (NMEA) ──► Navigator (Routes API, bám tuyến, đọc chỉ dẫn) ──────────────┤
                                                                             ▼
                                   AlertManager (ưu tiên + chống lặp) ──► Speaker (Piper TTS → loa)
                                                                             │
                   FastAPI: /stream.mjpg (video HUD) · /ws (trạng thái 5 Hz) · /api/route ──► Dashboard React
```

---

## 1. Phần cứng

| Linh kiện | Gợi ý | Ghi chú |
|---|---|---|
| Raspberry Pi 5 | 8 GB (4 GB vẫn chạy) | **Bắt buộc có Active Cooler** – chạy AI liên tục rất nóng |
| Camera | Camera Module 3 (66°) hoặc Wide (102°) | Cáp CSI 22-pin của Pi 5. Webcam USB cũng được |
| GPS | u-blox NEO-M8N / NEO-6M (UART) hoặc GPS USB (VK-162) | Anten đặt gần kính, nhìn được trời |
| Màn hình | 7" HDMI 1024×600 / Touch Display 2 | Giao diện tự co giãn 800×480 → 1920×1080 |
| Loa | Loa USB, loa màn hình HDMI hoặc Bluetooth | **Pi 5 không có jack 3.5 mm** |
| Nguồn | DC-DC 12V → 5.1V **5A** cổng USB-C | Nguồn yếu → Pi giảm xung, giật hình |
| Mạng | Phát Wi-Fi từ điện thoại / USB 4G | Cần cho Google Maps. Cảnh báo va chạm & biển báo chạy offline |
| Tuỳ chọn | Raspberry Pi AI HAT+ (Hailo) | Tăng lên 30+ FPS (cần thêm backend Hailo) |

### Đấu GPS UART (NEO-6M / NEO-M8N)

| Module GPS | Raspberry Pi 5 (chân header) |
|---|---|
| VCC | Pin 1 (3.3 V) – hoặc Pin 2 (5 V) nếu module có ổn áp |
| GND | Pin 6 |
| TX  | **Pin 10 – GPIO15 (RXD)** |
| RX  | **Pin 8 – GPIO14 (TXD)** |

GPS USB: chỉ cần cắm, đổi `gps.port` thành `/dev/ttyACM0` (hoặc `/dev/ttyUSB0`).

---

## 2. Cài đặt

1. Ghi **Raspberry Pi OS (64-bit) bản Desktop** bằng Raspberry Pi Imager (Bookworm hoặc Trixie đều được), bật SSH + Wi-Fi.
2. Chép thư mục dự án vào **`~/adas-pi5`** rồi:
   ```bash
   cd ~/adas-pi5
   chmod +x install.sh && ./install.sh --uart     # bỏ --uart nếu dùng GPS USB
   sudo reboot
   ```
   Script sẽ: cài picamera2/rpicam/espeak-ng → tạo `.venv` (dùng chung picamera2 hệ thống) → cài Ultralytics, NCNN,
   FastAPI, Piper → tải giọng đọc tiếng Việt → cấp quyền cổng serial → bật UART0.
3. Kiểm tra từng phần:
   ```bash
   source .venv/bin/activate
   python tools/camera_test.py          # FPS camera + ảnh camera_test.jpg (có vẽ vùng làn & vùng biển báo)
   python tools/gps_monitor.py          # đem ra ngoài trời, chờ "FIX"
   python tools/benchmark.py            # tốc độ model trên Pi
   aplay /usr/share/sounds/alsa/Front_Center.wav   # thử loa
   ```

---

## 3. Google Maps API key

1. Vào **console.cloud.google.com** → tạo Project → gắn **Billing** (bắt buộc kể cả dùng miễn phí).
2. *APIs & Services → Library* → bật **Routes API** và **Maps JavaScript API**.
3. Tạo **2 key** (an toàn hơn dùng chung):
   - **Key máy chủ** – *API restrictions*: chỉ *Routes API*.
   - **Key trình duyệt** – *API restrictions*: chỉ *Maps JavaScript API*; *Application restrictions → Websites*:
     `http://localhost:8000/*`, `http://<ip-pi>:8000/*`.
4. Tạo file `~/adas-pi5/.env` (không chia sẻ file này):
   ```bash
   GOOGLE_ROUTES_API_KEY=AIza...máy-chủ
   GOOGLE_MAPS_JS_KEY=AIza...trình-duyệt
   ```
5. Chi phí: mỗi SKU nhóm *Essentials* có hạn mức miễn phí hằng tháng (Pro thấp hơn). `routing_preference: TRAFFIC_AWARE`
   và `travel_mode: TWO_WHEELER` có thể bị tính giá cao hơn – muốn tiết kiệm đặt `TRAFFIC_UNAWARE`.
   **Đặt Budget alert** trong Billing để không bị bất ngờ.

Không có key? Vẫn chạy được: bản đồ đơn giản (SVG) + **tuyến demo** để thử toàn bộ luồng dẫn đường.

---

## 4. Chạy

```bash
./run.sh                                         # chạy thật: camera + GPS theo config.yaml
./run.sh --source dashcam.mp4 --gps sim --demo-route   # thử trên bàn: video có sẵn + GPS giả lập chạy theo tuyến demo
./run.sh --source usb                            # webcam USB
./run.sh --no-web --window                       # chỉ cửa sổ OpenCV
./run.sh --source video.mp4 --offline --record out.mp4 --no-web   # xử lý video, xuất video có chú thích
```
Mở giao diện: **http://localhost:8000** (trên Pi) hoặc **http://\<ip-pi\>:8000** (điện thoại cùng mạng – tiện nhập điểm đến).
Chạm ô **Tìm đường** → gõ địa chỉ / chọn điểm yêu thích / *Tuyến demo*. Ở chế độ `--gps sim` có thanh kéo tốc độ để thử cảnh báo quá tốc độ.

### Tự khởi động khi bật xe
Bật *auto login* vào desktop (`sudo raspi-config` → System Options → Boot / Auto Login → Desktop Autologin), rồi:
```bash
./deploy/setup_autostart.sh       # chương trình chạy nền (systemd --user) + Chromium kiosk toàn màn hình
journalctl --user -u adas -f      # xem log
```

---

## 5. Hiệu chỉnh cho xe của anh

| Việc | Cách |
|---|---|
| **Vùng làn phía trước** (`risk.ego_zone`) | Mở dashboard, nhìn hình thang trên video, chỉnh 4 điểm (tỉ lệ 0–1) cho khớp làn xe của mình. Vật ngoài vùng này không bị cảnh báo |
| **Góc nhìn camera** (`camera.hfov_deg / vfov_deg`) | Camera Module 3: 66/41 · Wide: 102/67 · webcam: xem thông số |
| **Khoảng cách** (`risk.distance_scale`) | Nhờ 1 người đứng cách camera 10 m: `python tools/calibrate_distance.py --real 10` |
| **Độ nhạy cảnh báo** | `ttc_warn_s`, `ttc_danger_s`, `min_warn_dist_m`, `headway_s` (quy tắc 2 giây) |
| **Vùng tìm biển báo** (`models.signs.roi`) | Biển VN đặt lề phải → mặc định nửa phải/phía trên. Lái xe bên trái/biển treo cao thì nới rộng |
| **Tốc độ xử lý** | `models.objects.imgsz` 320–640, `models.signs.every_n_frames` 2–3 |

Khi xe đứng yên/chạy rất chậm (< 5 km/h, theo GPS) chương trình **không đọc** cảnh báo va chạm (tránh kêu liên tục lúc kẹt xe), chỉ hiển thị.

---

## 6. Model biển báo Việt Nam

Model COCO đi kèm chỉ biết **biển STOP** và **đèn giao thông**. Để đọc biển VN, train model riêng theo
**[training/README.md](training/README.md)** (có notebook Google Colab). Kết quả `signs_ncnn_model` chép vào `models/`
là chương trình tự nhận. Ý nghĩa/câu đọc của từng biển nằm trong `data/signs_vi.yaml` – sửa tuỳ ý.

---

## 7. Hiệu năng (ước tính trên Pi 5, CPU, có tản nhiệt)

| Tác vụ | Thời gian |
|---|---|
| YOLO26n NCNN – người/xe (imgsz 416) | ~35–50 ms |
| YOLO26n NCNN – biển báo (imgsz 640, cách 1 khung) | ~65–90 ms |
| Toàn hệ thống | ~8–12 FPS (đủ cho cảnh báo trong phố) |

Muốn mượt hơn: imgsz 320, `every_n_frames: 3`, hoặc AI HAT+ (Hailo). Theo dõi nhiệt độ CPU ở thanh trạng thái (đỏ khi ≥ 75 °C).

---

## 8. Cấu trúc thư mục

```
adas-pi5/
├── config.yaml              ← toàn bộ tham số
├── install.sh / run.sh
├── adas/                    ← mã nguồn Python
│   ├── main.py              điểm khởi chạy, ghép các luồng
│   ├── camera.py            Picamera2 / rpicam-vid / USB / file video (luôn lấy khung mới nhất)
│   ├── detector.py          bọc YOLO (NCNN/.pt/ONNX)
│   ├── tracker.py           bám đối tượng IoU
│   ├── risk.py              khoảng cách, TTC, vùng làn, mức nguy hiểm
│   ├── signs.py             tra cứu QCVN + xác nhận biển + tốc độ tối đa
│   ├── traffic_light.py     màu đèn (HSV)
│   ├── vision.py            luồng thị giác + vẽ HUD
│   ├── gps.py               NMEA serial + GPS giả lập
│   ├── navigation.py        Google Routes API, bám tuyến, đọc chỉ dẫn, tính lại đường
│   ├── tts.py               Piper/espeak-ng, hàng đợi ưu tiên
│   ├── alerts.py            gom cảnh báo, chống lặp
│   ├── vi_text.py           đọc số thành chữ tiếng Việt
│   ├── web.py               FastAPI: MJPEG, WebSocket, API
│   └── static/              dashboard React đã build
├── web/                     ← mã nguồn React (npm run build → adas/static)
├── data/signs_vi.yaml       ← ý nghĩa & câu đọc biển báo
├── data/demo_route.json     ← tuyến demo (Q.1, TP.HCM – tọa độ gần đúng)
├── models/                  ← yolo26n_ncnn_model (kèm sẵn), signs_ncnn_model (tự train), voices/
├── training/                ← train biển báo (script + Colab)
├── tools/                   ← camera_test, gps_monitor, benchmark, calibrate_distance, ui_preview, export_models
├── deploy/                  ← systemd user service + Chromium kiosk
└── tests/                   ← pytest (40 test cho các module thuần)
```

Sửa giao diện trên PC: `python tools/ui_preview.py` (dữ liệu giả, cổng 8001) rồi
`cd web && npm install && PI_HOST=http://localhost:8001 npm run dev`.

---

## 9. Xử lý sự cố

| Hiện tượng | Cách xử lý |
|---|---|
| Log báo `picamera2: ...` rồi chuyển sang `rpicam` | Bình thường – venv không import được picamera2 (lệch phiên bản numpy). Camera vẫn chạy qua `rpicam-vid` |
| Không mở được camera nào | `rpicam-hello --list-cameras`; kiểm tra cáp CSI (mặt tiếp xúc đúng chiều) |
| GPS mãi "chưa fix" | Ra ngoài trời 1–3 phút; `python tools/gps_monitor.py --raw` xem có câu `$GPRMC/$GNRMC` không; thử `--port /dev/serial0` |
| Không có tiếng | Chọn đầu ra âm thanh ở biểu tượng loa trên desktop; thử `player: [pw-play]` trong config |
| `Routes API lỗi 403` | Chưa bật Routes API / key bị giới hạn sai / chưa gắn Billing |
| Bản đồ báo lỗi tải | Kiểm tra mạng và key trình duyệt có cho phép đúng địa chỉ `http://...:8000/*` |
| FPS thấp, CPU > 80 °C | Lắp Active Cooler, giảm `imgsz`, tăng `every_n_frames` |

---

## ⚠️ Lưu ý

- Đây là **thiết bị hỗ trợ** mang tính nghiên cứu/học tập, **không thay thế sự chú ý của tài xế** và chưa được kiểm định
  như hệ thống ADAS thương mại. Không thao tác màn hình khi đang lái – nhập điểm đến trước khi xuất phát.
- Gắn camera/màn hình không che tầm nhìn, dây gọn gàng, cố định chắc chắn.
- Ultralytics YOLO theo giấy phép **AGPL-3.0**. Dùng cho sản phẩm thương mại đóng mã nguồn cần mua giấy phép Enterprise của Ultralytics.
- Dữ liệu bản đồ/chỉ đường thuộc Google – tuân thủ Điều khoản Google Maps Platform.

---
*AI Học Lập Trình – Trương Tấn Nghĩa*
