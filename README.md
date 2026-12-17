# 🚦 Thiết bị cảnh báo giao thông kiểu Vietmap trên Raspberry Pi 5 / Pi 4

Thiết bị gắn trên xe dùng **GPS + cơ sở dữ liệu điểm cảnh báo + camera AI** để:

| Chức năng | Cách làm |
| --- | --- |
| **Cảnh báo tốc độ** – luôn biết giới hạn hiện hành và **nguồn** của nó | `SpeedLimitResolver`: biển **P.127 camera vừa xác nhận** > **điểm biển trong CSDL** (đúng vị trí + hướng đi) > **tốc độ mặc định theo Thông tư 38/2024/TT-BGTVT** (trong/ngoài khu đông dân cư theo biển R.420/R.421, loại xe, loại đường) |
| **Camera phạt nguội, biển cấm, trường học, điểm đen…** | CSDL SQLite; mỗi chu kỳ lấy các điểm **phía trước** trong hành lang **±30°**, bán kính **500 m**, đúng chiều áp dụng → đọc ở mốc **500 / 200 m**: *"Phía trước ba trăm mét có camera phạt nguội, tốc độ tối đa sáu mươi"* |
| **Tự học bản đồ biển báo** (điểm mới) | Camera xác nhận biển → lưu kèm **vị trí ước lượng + hướng đi**, gộp các lần thấy trong **30 m**, độ tin cậy tăng theo số lần thấy → **lần sau đi qua, báo trước khi camera nhìn thấy biển** |
| **Quá tốc độ 3 mức** | vượt 1–5 km/h: hiện chữ · > 5 km/h: đọc cảnh báo · > 10 km/h: **beep** + đọc; có trễ (hysteresis) và chống lặp |
| **Nạp dữ liệu** | Script **OpenStreetMap** (Overpass: `maxspeed`, `highway=speed_camera`) cho một tỉnh/thành · nhập/xuất **CSV / GeoJSON** · nút **"+ Camera tại đây"** 1 chạm trên dashboard |
| **Chỉ đường** | **Miễn phí, không cần key**: bản đồ OpenStreetMap + tìm đường OSRM + tìm địa điểm Nominatim, câu hướng dẫn tiếng Việt. Có Google key thì dùng Google Routes API + Maps JavaScript API. Tự tính lại khi đi lệch |
| **Giọng nói tiếng Việt offline** | Piper TTS `vi_VN-vais1000-medium` (**kèm sẵn**); Pi OS 32-bit dùng kho câu Piper đọc sẵn `vi_pack.zip`, espeak-ng chỉ đọc tên đường lạ |
| **Màn hình** | Dashboard React: vòng giới hạn tốc độ lớn + nguồn dữ liệu, danh sách cảnh báo phía trước kèm khoảng cách, điểm cảnh báo trên bản đồ. Chạy được **không cần camera** |
| **Cảnh báo người phía trước**, đèn giao thông | YOLO26n nhận diện người trong vùng làn phía trước, ước lượng khoảng cách và thời gian va chạm → *"Chú ý, có người đi bộ phía trước"*, quá gần thì beep + *"Nguy hiểm! Có người phía trước, phanh ngay!"*. **Bật mặc định** cho người đi bộ (`risk.watch: [pedestrian]`); thêm `vehicle`, `two_wheeler`, `animal` để cảnh báo cả ô tô, xe máy, động vật |

```text
                  ┌──────────── RoadAlertEngine (5 Hz, theo GPS) ────────────┐
 GPS (NMEA) ─────►│ odometer · hướng đi                                      │
                  │ PointDB.corridor(±30°, 500 m, đúng chiều) ──► mốc 500/200 m ├──► AlertManager ──► Piper TTS → loa
 CSDL SQLite ◄───►│ phát hiện ĐI QUA điểm ──► SpeedLimitResolver              │     (ưu tiên, chống lặp,
 (OSM, nhập tay,  │ tốc độ GPS vs giới hạn ──► quá tốc độ 3 mức                │      quá tốc độ 3 mức)
  camera tự học)  └───────────────▲──────────────────────────────────────────┘
                                  │ biển vừa xác nhận (P.127, DP.127, R.420/421, biển cấm…)
 Camera ──► YOLO biển báo (ROI) ──► SignTracker ──┘  + TỰ HỌC: PointDB.learn(vị trí, hướng)
        └─► YOLO26n COCO: đèn giao thông + người phía trước (risk.watch)
 Navigator (OSRM miễn phí / Google Routes API) ─────────────────────────────────────► AlertManager
 FastAPI: /ws (trạng thái 5 Hz) · /api/points · /api/points/here · /stream.mjpg ──► Dashboard React
```

📘 Thuyết minh đồ án (kiến trúc, thuật toán, so sánh với Vietmap, kết quả kiểm thử): **[docs/THUYET_MINH.md](docs/THUYET_MINH.md)**

---

## 1. Phần cứng

| Linh kiện | Gợi ý | Ghi chú |
| --- | --- | --- |
| Raspberry Pi | **Pi 5** (khuyên dùng) hoặc **Pi 4** 4–8 GB | Có tản nhiệt + quạt khi chạy AI liên tục. Pi 4: xem mục 1.2 |
| GPS | u-blox NEO-M8N / NEO-6M (UART) hoặc GPS USB (VK-162) | **Bắt buộc** – mọi cảnh báo tốc độ/camera dựa trên GPS. Anten đặt gần kính |
| Camera | Camera Module 3 (66°), Wide (102°) hoặc Module 2 (imx219, 62°) | **Tuỳ chọn** – để đọc biển thật và tự học. Webcam USB cũng được |
| Màn hình | 7" HDMI 1024×600 / Touch Display 2 | Giao diện tự co giãn 800×480 → 1920×1080, xem được trên điện thoại |
| Loa | Loa USB, loa màn hình HDMI hoặc Bluetooth | **Pi 5 không có jack 3.5 mm** (Pi 4 có) |
| Nguồn | DC-DC 12V → 5.1V cổng USB-C: **5A** cho Pi 5, **3A** cho Pi 4 | Nguồn yếu → Pi giảm xung |
| Mạng | Wi-Fi điện thoại / USB 4G | Chỉ cần cho bản đồ + chỉ đường. **Cảnh báo tốc độ, camera, biển báo chạy offline** |

### 1.1 Đấu GPS UART (NEO-6M / NEO-M8N) – giống nhau trên Pi 4 và Pi 5

| Module GPS | Raspberry Pi (chân header) |
| --- | --- |
| VCC | Pin 1 (3.3 V) – hoặc Pin 2 (5 V) nếu module có ổn áp |
| GND | Pin 6 |
| TX  | **Pin 10 – GPIO15 (RXD)** |
| RX  | **Pin 8 – GPIO14 (TXD)** |

GPS USB: chỉ cần cắm. Mặc định `gps.port: auto` tự dò: GPS USB → UART chân 8/10 (**Pi 5: `/dev/ttyAMA0`, Pi 4: `/dev/serial0`**)
và tự dò baud 9600 / 38400 / 115200.

**GPS có cập nhật vị trí liên tục không?** Có. Module u-blox gửi vị trí **liên tục**, mặc định **1 lần/giây (1 Hz)** –
ở 60 km/h tức mỗi 16,7 m có một vị trí mới. Khi khởi động, chương trình tự cấu hình module lên **5 Hz** (mỗi 3,3 m),
chế độ động học "ô tô", chỉ giữ câu RMC + GGA và đổi baud lên 38400 cho đủ băng thông (`gps.ublox` trong `config.yaml`).
Module không lưu cấu hình khi mất nguồn lâu nên mỗi lần chạy đều cấu hình lại. Kiểm tra bằng
`python tools/gps_monitor.py` – cột **Hz** là số vị trí nhận được mỗi giây (dashboard cũng hiện ở thanh trạng thái).

### 1.2 Dùng Raspberry Pi 4

Code chạy được trên Pi 4 (Raspberry Pi OS 64-bit), chương trình **tự nhận Pi 4** (`board: auto`) và áp khối
`profiles.pi4` trong `config.yaml`:

| Khác biệt | Pi 4 | Đã xử lý |
| --- | --- | --- |
| UART chân 8/10 | `/dev/ttyAMA0` là của **Bluetooth**; chân 8/10 chỉ có mini-UART (`/dev/ttyS0`) | `./install.sh --uart` thêm `enable_uart=1` + `dtoverlay=disable-bt` → GPS ở `/dev/serial0`; `gps.port: auto` tự chọn đúng. Bluetooth onboard bị tắt → dùng loa jack 3.5 mm / USB / HDMI |
| CPU chậm hơn Pi 5 khoảng 2–3 lần | Đo trên Pi 4 chạy Raspberry Pi OS **32-bit**: người/xe/đèn ~335 ms, biển báo ~1050 ms mỗi lần, ~2,4 khung/giây | Dùng model kèm sẵn `yolo26n_320_ncnn_model` (nhanh hơn ~35% so với bản 416); biển báo bản 512×352, chạy 1/2 khung; lượt chạy biển thì bỏ model người/đèn (trừ khi vừa thấy người phía trước); **xác nhận khi thấy 2 trong 3 lần, hoặc ngay lần đầu nếu model chắc từ 85%** (thay vì 3/5 – kịp báo trước khi xe chạy qua biển); video lên web 800 px, 10 FPS |
| Camera | Cáp CSI 15 chân chuẩn | Camera Module 2 / 3 dùng bình thường (`picamera2` / `rpicam`) |
| Cảnh báo tốc độ, camera phạt nguội, CSDL | Gần như không tốn CPU | Không khác Pi 5 – chạy được cả khi không có camera (`--source none`) |

---

## 2. Cài đặt

1. Ghi **Raspberry Pi OS (64-bit) bản Desktop** (Bookworm hoặc Trixie), bật SSH + Wi-Fi.
2. Tải dự án về **`~/adas-pi5`** rồi:
   ```bash
   git clone https://github.com/TruongTanNghia/adas-pi5.git ~/adas-pi5
   cd ~/adas-pi5
   chmod +x install.sh && ./install.sh --uart     # bỏ --uart nếu dùng GPS USB
   sudo reboot
   ```
   Repo **đã kèm sẵn** model YOLO26n (NCNN + `.pt` gốc), **model biển báo Việt Nam 82 lớp** (mục 8) và giọng
   Piper tiếng Việt – không cần tải thêm.
3. Kiểm tra:
   ```bash
   source .venv/bin/activate
   python tools/simulate_drive.py       # mô phỏng toàn bộ luồng cảnh báo, không cần phần cứng
   python tools/gps_monitor.py          # đem ra ngoài trời, chờ "FIX"; cột Hz ≈ 5 là GPS đã cấu hình
   python tools/camera_test.py          # (nếu có camera) FPS + ảnh camera_test.jpg
   python tools/test_signs.py           # model biển báo trên 77 ảnh mẫu test_images/bien_bao (cách thử trước camera: README trong đó)
   pytest -q                            # 80 test
   ```

---

## 3. Chạy

```bash
./run.sh                                             # chạy thật: GPS + camera (nếu có) theo config.yaml
./run.sh --source none                               # KHÔNG camera: chỉ GPS + CSDL điểm cảnh báo (giống Vietmap)
./run.sh --source none --gps sim --demo-route        # thử trên bàn: GPS giả lập chạy tuyến demo + 8 điểm mẫu
./run.sh --source dashcam.mp4 --gps sim --demo-route # + video có sẵn để thử nhận diện biển / tự học
./run.sh --no-web --window                           # chỉ cửa sổ OpenCV
```
Mở giao diện: **http://localhost:8000** (trên Pi) hoặc **http://\<ip-pi\>:8000** (điện thoại cùng mạng).
Không mở được camera thì chương trình **tự chuyển sang chế độ chỉ GPS** thay vì dừng.

`--demo-route` dùng CSDL riêng `cache/demo_points.db` (nạp từ `data/demo_points.geojson`) nên không làm bẩn CSDL thật.
Ở chế độ `--gps sim`, chạm ô **Tìm đường** để kéo thanh tốc độ – thử 3 mức quá tốc độ khi qua biển 40.

### Mô phỏng toàn bộ luồng (không cần gì)
```bash
python tools/simulate_drive.py
```
In dòng thời gian mọi câu cảnh báo trên tuyến demo 1,3 km, 2 lượt: lượt 1 camera "thấy" biển W.224 và **tự học**;
lượt 2 biển đó được **báo trước từ CSDL**, camera thấy lại thì không đọc lặp mà tăng số lần xác nhận.

### Tự khởi động khi bật xe
Bật *Desktop Autologin* (`sudo raspi-config` → System Options → Boot / Auto Login), rồi:
```bash
./deploy/setup_autostart.sh       # systemd --user + Chromium kiosk toàn màn hình
journalctl --user -u adas -f      # xem log
```

---

## 4. Giới hạn tốc độ

Màn hình **luôn** hiện một giới hạn và nguồn của nó:

| Nguồn | Hiển thị | Khi nào |
| --- | --- | --- |
| Camera | `Biển P.127 · camera` | Model biển báo vừa xác nhận biển tốc độ (≥ 3/5 lần suy luận; Pi 4: 2/3) |
| CSDL | `CSDL · OpenStreetMap` / `camera tự học` / `nhập tay` | Xe vừa **đi qua** một điểm biển tốc độ đúng chiều |
| Mặc định | `Mặc định TT 38/2024` – *Trong khu đông dân cư · đường hai chiều · ô tô* | Không có hai nguồn trên |

Tốc độ mặc định (`data/speed_rules_vn.yaml`, theo Thông tư 38/2024/TT-BGTVT, không áp dụng cao tốc):

| | Đường đôi / một chiều ≥ 2 làn | Đường hai chiều / một chiều 1 làn |
| --- | --- | --- |
| **Trong khu đông dân cư** (mọi xe cơ giới) | 60 | 50 |
| Ngoài KDC – ô tô con ≤ 28 chỗ, tải ≤ 3,5 t (`car`) | 90 | 80 |
| Ngoài KDC – ô tô > 28 chỗ, tải > 3,5 t (`heavy`) | 80 | 70 |
| Ngoài KDC – **xe máy (mô tô)**, xe buýt, đầu kéo (`motorbike`) | 70 | 60 |
| Ngoài KDC – ô tô kéo rơ moóc, xi téc (`trailer`) | 60 | 50 |
| Xe gắn máy < 50 cm³ (`moped`) – mọi nơi | 40 | 40 |

Chọn trong `config.yaml` → `speed_limit.vehicle` / `road_type`, hoặc đổi nhanh trong ngăn **Tìm đường → Cảnh báo tốc độ**.
Trong / ngoài khu đông dân cư tự đổi khi gặp biển **R.420 / R.421** (camera hoặc CSDL) và được nhớ qua các lần khởi động.

Giới hạn của biển được giữ đến khi: gặp biển mới / **DP.127** / **DP.135**, đổi khu dân cư, **xe rẽ sang đường khác**
(hướng đi đổi ≥ 60° trong 50 m), hoặc quá 3 km. Điểm CSDL nằm sau biển camera > 150 m được coi là biển mới hơn.

---

## 5. Dữ liệu điểm cảnh báo

CSDL: `data/points.db` (SQLite, mỗi xe một file, không đưa lên git). Loại điểm:
`speed_limit` biển tốc độ · `speed_end` hết hạn chế · `speed_camera` **camera phạt nguội** · `traffic_camera` camera giám sát/đèn đỏ ·
`prohibitory` biển cấm · `mandatory` hiệu lệnh · `warning` nguy hiểm · `school` trường học · `black_spot` điểm đen ·
`residential_start` / `residential_end` (R.420/R.421) · `railway` · `toll`.

| Cách nạp | Lệnh |
| --- | --- |
| **OpenStreetMap** cho một tỉnh/thành | `python tools/import_osm.py --area "Hồ Chí Minh"` (hoặc `--bbox nam,tây,bắc,đông`; `--save f.json` để nạp lại offline) |
| Nhập file CSV / GeoJSON | `python tools/points.py import diem.csv` – nhập lại không trùng |
| Xuất / sao lưu | `python tools/points.py export diem.geojson` · hoặc nút ⬇ GeoJSON / CSV trên dashboard |
| Thêm tay | Nút **"+ Camera tại đây"** (1 chạm, có *Hoàn tác*) · `python tools/points.py add --type speed_camera --lat … --lon … --heading 135` |
| Xem / dọn | `python tools/points.py stats` · `list --near 10.7769,106.7009` · `delete 42` · `prune --source camera --max-conf 0.5` |
| **Tự học** | Tự động khi camera xác nhận biển (cần model biển báo VN) |

Cột CSV: `id,type,code,name,lat,lon,heading,value,source,confirmations,confidence,created_at,updated_at,ext_id`
— `heading` là **hướng áp dụng** (độ, 0 = Bắc, 90 = Đông), để trống = cả hai chiều.

> Độ phủ `maxspeed` của OSM tại Việt Nam còn thưa và gần như chưa có `speed_camera` – thử nghiệm khung Quận 1 (TP.HCM)
> lấy được 253 đoạn đường có `maxspeed`, 0 camera. Vì vậy camera tự học + nhập tay là nguồn bổ sung quan trọng.

---

## 6. Hiệu chỉnh

| Việc | Cách |
| --- | --- |
| Loại xe / loại đường | `speed_limit.vehicle`, `speed_limit.road_type` hoặc đổi trên dashboard |
| Mốc đọc cảnh báo | `road_alerts.announce_m: [500, 200]`; hành lang `half_angle_deg`, bán kính `radius_m` |
| Ngưỡng quá tốc độ | `alerts.overspeed.voice_kmh` (5), `beep_kmh` (10), `voice_cooldown_s` |
| Chỉ tin biển tự học đã thấy ≥ 2 lần | `road_alerts.learn.min_confirmations_to_warn: 2` |
| Vùng tìm biển trên ảnh | `models.signs.roi` – biển VN đặt lề phải → mặc định nửa phải/phía trên |
| Góc nhìn camera | `camera.hfov_deg / vfov_deg` = `auto`: tự tính theo cảm biến (Module 2 ≈ 62×37, Module 3: 66×41 ở khung 16:9) – dùng để ước lượng vị trí biển khi tự học. `camera.full_fov: true` buộc đọc toàn khung cảm biến (mặc định libcamera chọn chế độ cắt giữa ở 1280×720 → góc nhìn hẹp gần một nửa) |
| Cảnh báo người / xe phía trước | Mặc định chỉ người đi bộ: `risk.watch: [pedestrian]`; thêm `vehicle`, `two_wheeler`, `animal` để cảnh báo cả xe, động vật; `risk.enabled: false` để tắt. Chỉnh `risk.ego_zone` cho khớp làn, `python tools/calibrate_distance.py --real 10` |

---

## 7. Chỉ đường

**Mặc định không cần làm gì**: không có Google key thì máy tự dùng OpenStreetMap – miễn phí, không đăng ký, không
gắn thẻ. Bấm khung chỉ đường trên dashboard, gõ **tên địa điểm** (ví dụ `Chợ Bến Thành`, `Sân bay Tân Sơn Nhất`)
hoặc tọa độ `10.7725, 106.698`. Máy tìm quanh vị trí xe trước (30 km), rồi mới tìm cả nước; tên điểm tìm được hiện
trên khung dẫn đường để kiểm tra. Địa chỉ có số nhà kém chính xác hơn Google (dữ liệu số nhà ở Việt Nam trên OSM còn
thưa) – nên gõ tên địa điểm/tên đường. Máy chủ công cộng OSRM/Nominatim chỉ dành cho lưu lượng nhỏ, đủ cho một thiết
bị; không có dữ liệu kẹt xe.

### Tuỳ chọn: Google Maps API key (bản đồ/chỉ đường của Google, có tính kẹt xe)

1. **console.cloud.google.com** → tạo Project → gắn **Billing**.
2. Bật **Routes API** và **Maps JavaScript API**; tạo 2 key: *máy chủ* (chỉ Routes API) và *trình duyệt*
   (chỉ Maps JavaScript API, giới hạn website `http://localhost:8000/*`, `http://<ip-pi>:8000/*`).
3. Tạo file `~/adas-pi5/.env` (không chia sẻ):
   ```bash
   GOOGLE_ROUTES_API_KEY=AIza...máy-chủ
   GOOGLE_MAPS_JS_KEY=AIza...trình-duyệt
   ```
4. Đặt **Budget alert** trong Billing. Không có key vẫn chạy: bản đồ SVG đơn giản + tuyến demo.

---

## 8. Model biển báo Việt Nam

Repo **kèm sẵn** model biển báo Việt Nam **YOLO11s – 82 lớp** (Hugging Face `star092304/traffic-sign-detection-vietnam-yolo`,
Apache-2.0): biển tốc độ 10–120 km/h, hết hạn chế, cấm, nguy hiểm, hiệu lệnh, **khu đông dân cư / hết khu đông dân cư**,
**đường có camera giám sát**… Bản 640 (`models/signs_ncnn_model`) cho Pi 5, bản 512×352 (`models/signs_512x352_ncnn_model`)
tự dùng trên Pi 4. Tự kiểm tra trên 40 ảnh test: recall 0.93 / precision 0.97 (bản 640) – chi
tiết trong `models/signs_ncnn_model/MODEL_CARD.md`.

Tên lớp tiếng Anh được ánh xạ sang mã QCVN trong `data/signs_vi.yaml` (mục `aliases`, kiểm tra bởi
`tests/test_signs_model.py`): biển tốc độ → cập nhật giới hạn; `End of 50km/h` → hết hạn chế; R.420/R.421 → đổi tốc độ mặc
định; biển camera giám sát → tự học điểm camera vào CSDL. Muốn chính xác hơn trên đường thật, train tiếp bằng ảnh quay
từ camera trên xe theo **[training/README.md](training/README.md)** rồi xuất đè vào `models/signs_ncnn_model`.

---

## 9. Hiệu năng (ước tính Pi 5, CPU, có tản nhiệt)

| Tác vụ | Thời gian |
| --- | --- |
| Truy vấn hành lang `corridor()`, CSDL 30 000 điểm | đo trên PC: 0,16 ms (12 điểm/km²) – 2,3 ms (300 điểm/km²); Pi 5 ước tính chậm hơn 2–3 lần, chạy 5 Hz |
| YOLO26n NCNN – đèn giao thông (imgsz 416) | ~35–50 ms |
| YOLO biển báo (imgsz 640, cách 1 khung) | ~65–90 ms |
| Piper tổng hợp 1 câu cảnh báo (~3 s âm thanh) | ~0,3–0,6 s (câu cố định được đệm sẵn) |

### 9.1 Model INT8 cho máy yếu (Pi 4)

Repo kèm bản INT8 của hai model (`models/*_int8_ncnn_model`, nhỏ hơn 2–4 lần). Bản INT8 giữ số thực những lớp
lượng tử hoá làm sai nhiều nhất (đo độ nhạy từng lớp), nên độ chính xác gần như bằng bản gốc:
biển báo 77/77/67/33 biển đúng (bản gốc 77/77/67/34, biển rộng 480/240/140/90 px); vật thể thấy lại 98%.
**Pi 4 tự dùng bản INT8** (`profiles.pi4 … int8: true`); bản INT8 nạp lỗi thì tự quay về bản gốc.
Muốn đo trên chính máy và để máy tự chọn (INT8 chậm hơn bản gốc thì tắt; ghi vào `config.local.yaml`,
`git pull` không đè):

```bash
python3 tools/benchmark.py --int8 --apply
```

Tự tạo lại: `python tools/quantize_ncnn.py models/<model>_ncnn_model` (xem đầu file để biết tuỳ chọn).

### 9.2 Đèn giao thông bằng OpenCV

Model AI thấy cột đèn thì OpenCV đọc màu trong khung đó mọi khung hình (kể cả khung model không chạy).
Model chưa thấy thì OpenCV tự tìm đốm sáng tròn trong vỏ đèn tối, lặp lại cùng chỗ 3 khung mới nhận, và:
không nhận đốm nằm trên người / xe model vừa thấy (áo đỏ, mũ, đèn hậu); **ban đêm không tự tìm**
(đèn hậu, chữ neon trên nền tối giống hệt đèn – thử trên video chạy đêm: 250/1116 khung báo nhầm → 0);
tự tìm không bao giờ đọc "Đèn xanh, có thể đi". Tham số `traffic_light.opencv` (mặc định ở `adas/config.py`, ghi đè trong `config.yaml`).

---

## 10. Cấu trúc thư mục

```text
adas-pi5/
├── config.yaml                 ← toàn bộ tham số
├── adas/
│   ├── main.py                 ghép các luồng; tự chuyển chế độ chỉ GPS khi không có camera
│   ├── speed_limit.py          SpeedLimitResolver + bảng TT 38/2024
│   ├── pointdb.py              CSDL điểm cảnh báo SQLite: hành lang ±30°, tự học (gộp 30 m), CSV/GeoJSON
│   ├── road_alerts.py          RoadAlertEngine: mốc 500/200 m, đi qua điểm, tự học từ camera, quá tốc độ
│   ├── osm_import.py           Overpass API -> điểm tốc độ / camera
│   ├── alerts.py               gom cảnh báo, ưu tiên, quá tốc độ 3 mức
│   ├── signs.py · vision.py    nhận diện + xác nhận biển báo, đèn giao thông, (va chạm)
│   ├── sign_check.py           soát lại chữ số, mũi tên, màu nền của biển (nhãn gốc của model có lỗi)
│   ├── sign_match.py           so với hình biển chuẩn QCVN: biển gần, in giấy, trên màn hình (không cần model)
│   ├── navigation.py           dẫn đường: chiếu GPS lên tuyến, đọc hướng dẫn, tính lại khi lệch
│   ├── osm_nav.py              chỉ đường miễn phí: OSRM + Nominatim, câu hướng dẫn tiếng Việt
│   ├── gps.py · geo.py         NMEA / GPS giả lập, hình học địa lý
│   ├── tts.py · vi_text.py     Piper / espeak-ng, đọc số tiếng Việt
│   ├── web.py                  FastAPI: WebSocket, API điểm cảnh báo, MJPEG
│   └── static/                 dashboard React đã build
├── web/                        mã nguồn React (npm run build -> adas/static)
├── data/
│   ├── speed_rules_vn.yaml     tốc độ mặc định TT 38/2024
│   ├── signs_vi.yaml           ý nghĩa & câu đọc biển báo (QCVN 41:2019)
│   ├── demo_route.json         tuyến demo (Q.1, TP.HCM – toạ độ gần đúng)
│   └── demo_points.geojson     8 điểm cảnh báo mẫu dọc tuyến demo
├── models/                     yolo26n_ncnn_model (416, Pi 5) + yolo26n_320_ncnn_model (Pi 4) + yolo26n.pt + voices/ + signs_ncnn_model / signs_512x352_ncnn_model (biển báo VN) – kèm sẵn
├── tools/                      simulate_drive, import_osm, points, make_demo_points, ui_preview, gps_monitor…
├── docs/THUYET_MINH.md         thuyết minh đồ án
└── tests/                      pytest: test_core.py (v1) + test_road.py (cảnh báo giao thông) + test_gps.py
```

Sửa giao diện trên PC: `python tools/ui_preview.py` (engine thật trên tuyến demo, cổng 8001; `--no-camera` để xem chế độ chỉ GPS) rồi
`cd web && npm install && PI_HOST=http://localhost:8001 npm run dev`.

---

## 11. Xử lý sự cố

| Hiện tượng | Cách xử lý |
| --- | --- |
| Giới hạn luôn là "Mặc định" | CSDL trống quanh khu vực → `tools/import_osm.py`, nhập file, hoặc chạy xe qua biển cho camera tự học |
| Không báo điểm dù ở gần | Điểm có `heading` ngược chiều xe, hoặc lệch > 30° so với hướng đi; xe đứng yên thì hướng GPS chưa có |
| `import_osm.py` báo 429/504 | Overpass công cộng đang bận – script tự thử lại; tỉnh lớn nên chia nhỏ bằng `--bbox` |
| pip báo `ResolutionImpossible` … `no matching distributions available for your environment: torch` | Thẻ nhớ đang chạy **Raspberry Pi OS 32-bit** (`getconf LONG_BIT` ra `32`; `uname -m` vẫn báo `aarch64` vì kernel 64-bit). `git pull` rồi chạy lại `./install.sh` – script tự cài **bản gọn**: GPS + cảnh báo tốc độ/camera phạt nguội + camera + AI nhận diện (model NCNN chạy bằng thư viện `ncnn` trực tiếp, kết quả trùng khớp Ultralytics, không cần PyTorch) + giọng Piper đọc sẵn + giao diện |
| `ModuleNotFoundError: No module named 'cv2'` (hoặc `ultralytics`) | Bước cài gói Python chưa xong. Bản `torch` trên PyPI kéo theo vài GB thư viện CUDA (`nvidia-*`) vô dụng trên Pi → đầy thẻ / lỗi giữa chừng. `git pull` rồi chạy lại `./install.sh` (bản mới cài torch CPU). Làm tay: `source .venv/bin/activate && pip cache purge && pip uninstall -y torch torchvision && pip install torch torchvision --index-url https://download.pytorch.org/whl/cpu && pip install -r requirements.txt` |
| Log `picamera2: ...` rồi chuyển `rpicam` | Bình thường – camera vẫn chạy qua `rpicam-vid` |
| `camera_test.py` báo "chế độ: mặc định libcamera" | Không đọc được danh sách chế độ cảm biến → góc nhìn có thể bị cắt hẹp; gửi kết quả `rpicam-hello --list-cameras` |
| `gps_monitor` báo "không thấy GPS" | Kiểm tra TX GPS → chân 10, RX → chân 8, GND chung; đã chạy `./install.sh --uart` và reboot chưa (**Pi 4 bắt buộc**, vì `/dev/ttyAMA0` mặc định là Bluetooth) |
| GPS mãi "chưa fix" (Hz > 0) | Module đã gửi dữ liệu nhưng chưa bắt vệ tinh: ra ngoài trời 1–3 phút, anten không bị che; `python tools/gps_monitor.py --raw` |
| Cột Hz chỉ ≈ 1 | Module không nhận lệnh cấu hình (không phải u-blox) – vẫn dùng được ở 1 Hz; hoặc tắt `gps.ublox.enabled` |
| Không có tiếng (YouTube vẫn có tiếng) | Mặc định `voice.player: auto` phát qua PipeWire như trình duyệt; xem dòng `Giọng đọc: …, phát bằng …` và cảnh báo `Không phát được âm thanh…` trong Terminal; chọn đầu ra bằng chuột phải biểu tượng loa trên desktop; giọng Piper cần `piper-tts >= 1.5` |
| Giao diện giật, câu cảnh báo bị mất (Pi 4) | Bản mới chạy AI ở **tiến trình riêng** (`models.ncnn_process: auto`) – Terminal có dòng `Model … chạy ở tiến trình riêng`; video lên giao diện theo `web.stream_fps`, khung nhận diện vẽ lên khi có kết quả (`AI 2.4/s` trên video là số lần nhận diện mỗi giây). Nếu lỗi tiến trình riêng: đặt `ncnn_process: false` |
| Tìm đường báo "Chưa có tín hiệu GPS" | Ở trong nhà GPS chưa fix nên chưa biết vị trí xe: đặt anten ngoài trời/sát cửa sổ. Đã từng có fix thì dùng vị trí GPS thật cuối cùng (`data/last_position.json`). Thử trong nhà: `./run.sh --gps sim` |
| Tìm đường báo "Không kết nối được máy chủ bản đồ" | Pi chưa có Internet (Wi-Fi / 4G), lỗi DNS hoặc giờ hệ thống sai: thử `ping -c 3 nominatim.openstreetmap.org` và `date`; dòng `Tìm đường thất bại: …` trong Terminal có chi tiết |
| Chạy `--gps sim` thấy 9 vệ tinh, vị trí luôn ở Quận 1 | Đó là GPS **giả lập** để thử trong nhà (số vệ tinh giả, vị trí `gps.sim_start`). Khi GPS thật đã từng bắt được vệ tinh, xe giả lập bắt đầu ở vị trí thật cuối cùng. Dùng thật: `./run.sh` (không `--gps sim`), anten ngoài trời |
| `Routes API lỗi 403` | Chưa bật Routes API / key giới hạn sai / chưa gắn Billing |

---

## ⚠️ Lưu ý

- Đây là **thiết bị hỗ trợ** mang tính nghiên cứu/học tập, **không thay thế sự chú ý của tài xế** và biển báo thực tế.
  Dữ liệu điểm cảnh báo có thể thiếu hoặc lỗi thời; bảng tốc độ mặc định cần đối chiếu văn bản gốc.
- Không thao tác màn hình khi đang lái – nút "+ Camera tại đây" nên do người ngồi cạnh bấm.
- YOLO (Ultralytics) theo giấy phép **AGPL-3.0**. Giọng Piper `vi_VN-vais1000-medium`: dữ liệu VAIS-1000, **CC BY 4.0**.
  Dữ liệu OSM © OpenStreetMap contributors, **ODbL** (bản đồ nền, tìm đường OSRM, tìm địa điểm Nominatim – dùng theo
  chính sách sử dụng của các máy chủ công cộng). Bản đồ/chỉ đường Google tuân thủ Điều khoản Google Maps Platform.

---
*AI Học Lập Trình – Trương Tấn Nghĩa*
