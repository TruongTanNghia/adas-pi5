# THUYẾT MINH ĐỒ ÁN

## Thiết bị cảnh báo giao thông kiểu Vietmap trên Raspberry Pi 5 / Pi 4 – camera tự học bản đồ biển báo

> Mã nguồn: <https://github.com/TruongTanNghia/adas-pi5> · Hướng dẫn cài đặt và sử dụng: [README.md](../README.md)

---

## 1. Đặt vấn đề

Tại Việt Nam, lỗi **chạy quá tốc độ** là một trong những lỗi bị xử phạt nhiều nhất, và hệ thống **camera giám sát
phạt nguội** ngày càng dày. Tài xế thường không nắm được giới hạn tốc độ hiện hành vì:

- biển P.127 bị che khuất, đặt xa, hoặc đã đi qua từ lâu;
- khi không có biển, giới hạn phụ thuộc **khu đông dân cư**, **loại đường** và **loại xe** theo
  Thông tư 38/2024/TT-BGTVT – khó nhớ khi đang lái;
- vị trí camera phạt nguội, trường học, điểm đen không được báo trước.

Các thiết bị cảnh báo giao thông thương mại (tiêu biểu là Vietmap) giải quyết bằng **GPS + cơ sở dữ liệu điểm cảnh báo**
do hãng xây dựng. Đồ án này hiện thực một thiết bị cùng chức năng trên Raspberry Pi 5 (hoặc Pi 4) với mã nguồn mở, và bổ sung
một điểm mới: **camera AI tự học bản đồ biển báo** – biển do camera nhận diện được lưu kèm vị trí và hướng đi, để những lần
sau thiết bị báo trước khi camera nhìn thấy biển.

## 2. Mục tiêu và phạm vi

| # | Yêu cầu | Hiện thực |
| --- | --- | --- |
| 1 | Giới hạn tốc độ hiện hành theo thứ tự ưu tiên, luôn hiển thị giá trị + nguồn | `adas/speed_limit.py` – `SpeedLimitResolver` |
| 2 | CSDL điểm cảnh báo SQLite, truy vấn điểm phía trước trong hành lang ±30°, 500 m | `adas/pointdb.py` – `PointDB` |
| 3 | Cảnh báo giọng nói ở mốc 500/200 m; đi qua điểm biển thì cập nhật giới hạn | `adas/road_alerts.py` – `RoadAlertEngine` |
| 4 | Tự học bản đồ biển báo từ camera, gộp trong 30 m, độ tin cậy tăng theo số lần thấy | `PointDB.learn()`, `RoadAlertEngine.on_camera_sign()` |
| 5 | Nạp dữ liệu OSM, nhập/xuất CSV/GeoJSON, nút "thêm camera" 1 chạm | `adas/osm_import.py`, `tools/import_osm.py`, `tools/points.py`, API `/api/points/*` |
| 6 | Quá tốc độ 3 mức (chữ / giọng / beep), chống lặp | `AlertManager.check_overspeed()` |
| 7 | Giữ dẫn đường Google Maps, model biển báo, giọng Piper | `navigation.py`, `signs.py`, `tts.py` (giữ nguyên từ v1) |
| 8 | Dashboard: vòng giới hạn lớn + nguồn, danh sách phía trước, điểm trên bản đồ | `web/src/components/Road.jsx`, `MapView.jsx` |
| 9 | Unit test + điểm mẫu chạy mô phỏng toàn luồng | `tests/test_road.py`, `data/demo_points.geojson`, `tools/simulate_drive.py` |

**Ngoài phạm vi:** đường cao tốc (giới hạn trên cao tốc lấy từ biển/CSDL), khớp bản đồ theo đồ thị đường (map-matching),
đồng bộ CSDL giữa nhiều xe. Cảnh báo va chạm từ v1 được giữ lại như **tính năng phụ**, tắt mặc định.

## 3. Khảo sát và so sánh với thiết bị kiểu Vietmap

Bảng dưới so sánh **mô hình hoạt động chung** của thiết bị cảnh báo thương mại với đồ án; tính năng cụ thể của từng model
thương mại khác nhau và cần đối chiếu tài liệu của hãng.

| Tiêu chí | Thiết bị thương mại (kiểu Vietmap) | Đồ án này |
| --- | --- | --- |
| Nguồn dữ liệu điểm | CSDL do hãng thu thập, cập nhật qua phần mềm/ứng dụng | OSM + nhập tay (1 chạm) + nhập file CSV/GeoJSON + **camera tự học** |
| Biển mới / biển đổi giá trị | Chờ hãng cập nhật CSDL | Camera xác nhận ngay lần đầu đi qua, ghi vào CSDL; lần sau báo trước |
| Xác định giới hạn tốc độ | Theo CSDL | 3 tầng: **camera > CSDL > luật mặc định TT 38/2024**; luôn hiện nguồn |
| Khi khu vực chưa có dữ liệu | Tuỳ model | Luôn có giới hạn mặc định theo khu dân cư / loại đường / loại xe |
| Lọc theo hướng đi | Có | Có: hướng áp dụng của từng điểm + hành lang ±30° |
| Độ phủ, độ chính xác dữ liệu | Thường cao, được hãng kiểm định | Phụ thuộc OSM (thưa ở VN) và quá trình tự học – **điểm yếu chính** |
| Minh bạch, tuỳ biến | Mã nguồn và CSDL đóng | Mã nguồn mở, cấu hình YAML, CSDL SQLite mở, xuất được |
| Phần cứng | Thiết bị chuyên dụng, hoàn thiện | Raspberry Pi 5 / Pi 4 + GPS + camera (tuỳ chọn), tự lắp ráp |

**Điểm mới của đồ án:** vòng lặp *nhận diện → định vị → gộp → báo trước*: dữ liệu biển báo được **sinh ra từ chính
quá trình lái xe**, không phụ thuộc hoàn toàn vào nhà cung cấp dữ liệu, và độ tin cậy của mỗi điểm tăng dần theo số lần
camera xác nhận.

## 4. Kiến trúc hệ thống

### 4.1 Phần cứng

```mermaid
flowchart LR
  GPS["GPS NEO-M8N<br/>(UART / USB)"] --> PI["Raspberry Pi 5 / Pi 4"]
  CAM["Camera Module 2/3<br/>(tuỳ chọn)"] --> PI
  PI --> SCR["Màn hình 7&quot;<br/>Chromium kiosk"]
  PI --> SPK["Loa USB / HDMI"]
  PHONE["Điện thoại<br/>(Wi-Fi)"] <-->|"dashboard, nhập điểm đến"| PI
```

### 4.2 Các luồng phần mềm

```mermaid
flowchart TB
  subgraph gpsT["Luồng GPS"]
    NMEA["SerialGps / SimGps"]
  end
  subgraph roadT["Luồng RoadAlertEngine – 5 Hz"]
    ODO["odometer + hướng đi"] --> COR["PointDB.corridor()<br/>±30°, 500 m, đúng chiều"]
    COR --> ANN["mốc 500 / 200 m<br/>gộp câu"]
    COR --> PASS["phát hiện đi qua điểm"]
    PASS --> RES["SpeedLimitResolver"]
    RES --> OVR["quá tốc độ 3 mức"]
  end
  subgraph visT["Luồng thị giác (nếu có camera)"]
    YOLO["YOLO biển báo (ROI)"] --> TRK["SignTracker<br/>xác nhận 3/5"]
    COCO["YOLO26n COCO"] --> TL["đèn giao thông"]
  end
  NMEA --> ODO
  TRK -->|"on_camera_sign()"| RES
  TRK -->|"tự học: PointDB.learn()"| DB[("SQLite<br/>points.db")]
  DB --> COR
  ANN --> AM["AlertManager<br/>ưu tiên + chống lặp"]
  OVR --> AM
  NAV["Navigator<br/>Google Routes API"] --> AM
  AM --> TTS["Piper TTS → loa"]
  roadT --> WEB["FastAPI /ws 5 Hz"] --> UI["Dashboard React"]
  UI -->|"+ Camera tại đây"| DB
```

GPS u-blox gửi vị trí liên tục (mặc định 1 Hz); khi khởi động chương trình tự dò cổng/baud (Pi 4 và Pi 5 đặt UART chân 8/10
ở tên thiết bị khác nhau) và cấu hình module lên **5 Hz**, chế độ động học ô tô – ở 60 km/h khoảng cách giữa hai vị trí
giảm từ 16,7 m xuống 3,3 m. Trên Pi 4, chương trình tự áp cấu hình nhẹ hơn (model 320, biển báo 1/3 khung).

Thiết kế then chốt: **RoadAlertEngine chạy theo GPS, độc lập với camera**. Camera hỏng hoặc không lắp, thiết bị vẫn
hoạt động như một máy cảnh báo GPS thuần (`--source none`); camera chỉ bổ sung tầng ưu tiên cao nhất và nguồn dữ liệu
tự học.

### 4.3 Thứ tự ưu tiên giọng nói

| Mức | Cảnh báo |
| --- | --- |
| 0 | Va chạm nguy hiểm (nếu bật) – cắt ngang câu đang đọc |
| 1 | Quá tốc độ > 10 km/h (kèm beep) |
| 2 | Quá tốc độ > 5 km/h · điểm cảnh báo ở mốc 200 m · đèn đỏ · sắp rẽ |
| 3 | Điểm cảnh báo ở mốc 500 m · chỉ đường |
| 4 | Biển do camera vừa đọc |

Câu quá hạn (TTL) bị bỏ để không đọc thông tin đã lỗi thời.

## 5. Thiết kế chi tiết

### 5.1 Cơ sở dữ liệu điểm cảnh báo

Bảng `points` (SQLite, chế độ WAL để an toàn khi mất điện đột ngột):

| Cột | Ý nghĩa |
| --- | --- |
| `type` | `speed_limit`, `speed_end`, `speed_camera`, `traffic_camera`, `prohibitory`, `mandatory`, `warning`, `school`, `black_spot`, `residential_start`, `residential_end`, `railway`, `toll` |
| `code` | mã biển QCVN 41:2019 (P.127, DP.127, P.102…) |
| `lat`, `lon` | toạ độ WGS-84 |
| `heading` | **hướng áp dụng** (độ, 0 = Bắc); `NULL` = cả hai chiều |
| `value` | km/h với biển/camera tốc độ |
| `source` | `camera` (tự học) · `manual` · `osm` · `import` · `demo` |
| `confirmations`, `confidence` | số lần xác nhận, độ tin cậy |
| `created_at`, `updated_at` | ngày tạo / cập nhật |
| `ext_id` | khoá ngoài duy nhất (`osm:node/123`) để nhập lại không trùng |

Chỉ mục `(lat, lon)` cho phép lọc nhanh theo hình chữ nhật bao trước khi tính khoảng cách chính xác.

### 5.2 Truy vấn hành lang phía trước

Với xe tại $P$, hướng đi $\theta$ và một điểm $Q$:

1. Lọc thô bằng hình chữ nhật bao bán kính $R$ (chỉ mục SQL).
2. Khoảng cách $d$ (Haversine) và phương vị $\beta$ từ $P$ tới $Q$.
3. Góc lệch $\alpha = \mathrm{wrap}_{(-180,180]}(\beta - \theta)$; thành phần dọc $a = d\cos\alpha$, ngang $c = d\sin\alpha$.
4. Giữ điểm nếu: $d \le R$, $|\alpha| \le 30^\circ$, $a > 0$, và hướng áp dụng $h_Q$ thoả
   $h_Q = \text{NULL}$ hoặc $|\mathrm{wrap}(h_Q - \theta)| \le 45^\circ$.

Đo trên PC với CSDL 30 000 điểm: **0,16 ms/truy vấn** ở mật độ 12 điểm/km² và **2,3 ms** ở 300 điểm/km²
(gấp khoảng 5 lần mật độ dữ liệu OSM thực tế ở Quận 1) – dư sức chạy 5 Hz trên Pi 5.

### 5.3 Cảnh báo trước ở mốc 500 / 200 m

- Mỗi điểm được theo dõi có tập "mốc đã đọc". Khi $d$ lần đầu nhỏ hơn một mốc, mốc đó và các mốc lớn hơn được đánh dấu.
- **Tránh nói liền 2 lần:** nếu lần đầu thấy điểm đã cách mốc kế tiếp < 120 m (ví dụ thấy ở 300 m), mốc 200 m bị bỏ.
- **Gộp câu:** các điểm cách điểm dẫn đầu < 60 m được đọc chung một câu; camera đứng trước, biển tốc độ được lồng vào câu
  camera: *"Phía trước ba trăm mét có camera phạt nguội, tốc độ tối đa sáu mươi"*. Truy vấn lấy rộng thêm 60 m để điểm
  nằm ngay sau mốc 500 m vẫn được gộp.
- Camera không ghi giá trị: lấy biển tốc độ gần nhất nằm trước camera trên hành lang, nếu không có thì lấy giới hạn hiện hành.
- **Biển tốc độ cùng giá trị với giới hạn hiện hành thì không đọc** (dữ liệu OSM lặp mỗi 400 m sẽ không gây ồn).
- Số được đọc thành chữ (`vi_text.number_to_words`) để mọi bộ TTS phát âm đúng.

### 5.4 Phát hiện "đi qua điểm"

Điểm được coi là đã đi qua khi $d \le 15$ m, hoặc $a \le 3$ m và $|c| \le 30$ m. Điểm vừa qua không được theo dõi lại
trong 100 m tiếp theo (tránh tính 2 lần khi điểm vẫn còn hơi phía trước lúc vào bán kính 15 m – lỗi này được phát hiện
nhờ unit test). Khi đi qua nhiều điểm cùng chu kỳ, thứ tự áp dụng: khu dân cư → hết hạn chế → biển tốc độ.

### 5.5 SpeedLimitResolver

```mermaid
stateDiagram-v2
  [*] --> MacDinh
  MacDinh: Mặc định TT 38/2024<br/>(KDC, loại đường, loại xe)
  CSDL: CSDL – điểm biển vừa đi qua
  Camera: Camera – P.127 vừa xác nhận
  MacDinh --> CSDL: đi qua điểm speed_limit
  MacDinh --> Camera: camera xác nhận P.127
  CSDL --> Camera: camera xác nhận P.127
  Camera --> CSDL: đi qua điểm CSDL cách biển camera > 150 m
  Camera --> MacDinh: DP.127 / DP.135 · rẽ ≥ 60° · đổi KDC · quá 3 km
  CSDL --> MacDinh: DP.127 / DP.135 · rẽ ≥ 60° · đổi KDC · quá 3 km
```

- **Ưu tiên tại cùng vị trí:** trong 150 m sau biển camera, điểm CSDL (thường là cùng cột biển, có thể là dữ liệu cũ)
  không thay được biển camera. Xa hơn 150 m thì điểm CSDL là biển mới hơn → thay thế.
- **Khu đông dân cư:** R.420 / R.421 từ camera hoặc CSDL; trạng thái được lưu vào bảng `meta` để giữ qua các lần khởi động.
  Khi đổi khu, giới hạn biển cũ bị bỏ, trừ biển vừa thấy cùng cột (R.420 thường đi kèm P.127).
- **Rẽ sang đường khác:** `TurnDetector` báo rẽ khi hướng đi đổi ≥ 60° trong vòng 50 m (chỉ xét khi > 8 km/h vì hướng
  GPS ở tốc độ thấp không tin cậy). Đây là heuristic vì biển tốc độ gắn với tuyến đường đặt biển.
- **Bảng mặc định** (`data/speed_rules_vn.yaml`, Thông tư 38/2024/TT-BGTVT):

| | Đường đôi / một chiều ≥ 2 làn | Đường hai chiều / một chiều 1 làn |
| --- | --- | --- |
| Trong khu đông dân cư | 60 | 50 |
| Ngoài KDC – ô tô ≤ 28 chỗ, tải ≤ 3,5 t | 90 | 80 |
| Ngoài KDC – ô tô > 28 chỗ, tải > 3,5 t | 80 | 70 |
| Ngoài KDC – xe mô tô, xe buýt, đầu kéo | 70 | 60 |
| Ngoài KDC – ô tô kéo rơ moóc, xi téc | 60 | 50 |
| Xe gắn máy (mọi nơi, trần cứng) | 40 | 40 |

### 5.6 Quá tốc độ 3 mức

Với $\Delta = v_{GPS} - v_{max}$:

| Mức | Điều kiện | Hành động |
| --- | --- | --- |
| 1 | $1 \le \Delta \le 5$ | chỉ hiện chữ (số tốc độ đổi màu vàng) |
| 2 | $\Delta > 5$ | đọc *"Bạn đã chạy quá tốc độ. Tốc độ tối đa …"* |
| 3 | $\Delta > 10$ | **beep** + *"Quá tốc độ! Giảm tốc độ ngay…"*, vòng giới hạn nhấp nháy |

Chống lặp và nhiễu:
- **Trễ (hysteresis) 1 km/h** khi hạ mức: đang mức 3, phải xuống $\Delta \le 9$ mới về mức 2.
- Phải vượt liên tục **1,5 s** mới đọc (lọc gai tốc độ GPS).
- Chỉ đọc khi **lên mức cao hơn mức đã đọc**, hoặc hết cooldown (20 s cho mức 2, 8 s cho mức 3).
- Giới hạn tốc độ thay đổi → được đọc lại ngay; về dưới giới hạn → đặt lại.

### 5.7 Tự học bản đồ biển báo bằng camera (điểm mới)

```mermaid
sequenceDiagram
  participant Cam as Camera + YOLO biển báo
  participant Trk as SignTracker
  participant Eng as RoadAlertEngine
  participant DB as PointDB (SQLite)
  Cam->>Trk: phát hiện P.127-60 (mỗi khung)
  Trk->>Trk: xác nhận khi thấy ≥ 3/5 lần suy luận
  Trk->>Eng: on_camera_sign(biển, khung bao)
  Eng->>Eng: cập nhật giới hạn (ưu tiên cao nhất)
  Eng->>Eng: đã báo trước từ CSDL? → không đọc lại
  Eng->>Eng: ước lượng vị trí biển từ GPS + hướng + khung bao
  Eng->>DB: learn(loại, mã, giá trị, vị trí, hướng)
  DB-->>Eng: gộp với điểm cùng loại trong 30 m / tạo điểm mới
  Note over DB: Lần sau: corridor() trả về điểm này<br/>→ báo trước ở 500/200 m khi camera chưa thấy
```

**a) Ước lượng vị trí biển.** Biển tròn QCVN có đường kính $H \approx 0{,}7$ m. Theo mô hình camera lỗ kim:

$$f_y = \frac{H_{ảnh}/2}{\tan(\mathrm{vFOV}/2)},\qquad z = \frac{f_y\,H}{h_{px}},\qquad
\varphi = \arctan\frac{x_{tâm} - W/2}{f_x}$$

Vị trí biển là điểm cách xe $z/\cos\varphi$ mét theo phương vị $\theta + \varphi$ (kẹp $z$ trong 5–60 m; không có khung
bao thì lấy 20 m). Hướng áp dụng của biển = hướng đi của xe lúc thấy biển.

**b) Gộp các lần thấy.** Tìm điểm cùng `type` và `code`, trong bán kính 30 m, hướng lệch ≤ 45°. Nếu có:

$$\text{lat}' = \frac{w\cdot\text{lat} + \text{lat}_{mới}}{w+1},\quad w = \min(n, 20),\qquad
h' = \text{trung bình vòng tròn có trọng số của } h \text{ và } h_{mới}$$

Giới hạn trọng số 20 giúp điểm vẫn "trôi" theo dữ liệu mới nếu biển bị dời. Biển cùng chỗ nhưng chiều ngược lại, hoặc
khác loại biển, tạo điểm riêng.

**c) Độ tin cậy** tăng theo số lần xác nhận $n$, mỗi lần giảm một nửa phần "chưa chắc chắn":

$$c(n) = 1 - (1 - c_0)\cdot 0{,}5^{\,n-1}$$

với $c_0$ theo nguồn: camera 0,5 · OSM/nhập file 0,75 · nhập tay 0,9. Biển tự học: 0,5 → 0,75 → 0,875 → 0,94…
Một điểm OSM được camera xác nhận thêm cũng tăng độ tin cậy (0,75 → 0,875).

**d) Các tình huống đặc biệt**

| Tình huống | Xử lý |
| --- | --- |
| Biển bị xe buýt che rồi hiện lại → xác nhận lần 2 trong cùng lượt | Bỏ qua nếu xe chưa đi thêm 150 m kể từ lần học trước |
| Biển đổi giá trị (50 → 60) | Tin quan sát mới nhất, đặt lại `confirmations = 1` |
| Xe đứng yên / GPS kém | Chỉ học khi tốc độ ≥ 5 km/h (có hướng đi) và HDOP ≤ 5 |
| Biển đã được báo trước từ CSDL | Camera xác nhận lại thì **không đọc lặp**, chỉ +1 lần xác nhận |
| Lớp chung chung (GEN-P "biển cấm khác") | Không lưu – không đủ thông tin để báo trước |

### 5.8 Nạp dữ liệu

- **OpenStreetMap** (`tools/import_osm.py`): truy vấn Overpass theo ranh giới tỉnh/thành (`admin_level=4`) hoặc khung
  toạ độ, lấy `way[highway][maxspeed]`, `maxspeed:forward/backward` và `node[highway=speed_camera]`. Mỗi đường sinh
  điểm `speed_limit` ở đầu đường theo từng chiều xe chạy (xét `oneway`) và lặp lại mỗi 400 m để xe đi vào giữa đường
  vẫn sớm nhận giới hạn. Giá trị `mph` được đổi sang km/h; giá trị ngầm định (`VN:urban`) bỏ qua vì đã có bảng mặc định.
  Có thử lại giãn cách (5–10–20 s) và máy chủ dự phòng khi Overpass bận.
- **CSV / GeoJSON**: nhập/xuất hai chiều, nhận diện trùng bằng `ext_id` hoặc trùng loại/giá trị trong 3 m.
- **Nút "+ Camera tại đây"**: một chạm lưu camera phạt nguội tại vị trí + hướng hiện tại, thiết bị đọc xác nhận
  "Đã lưu camera phạt nguội", có nút *Hoàn tác* 7 giây.

### 5.9 Giao diện

| Màn hình chính (có camera) | Chế độ chỉ GPS + CSDL |
| --- | --- |
| ![dashboard](img/dashboard.png) | ![gps only](img/gps_only.png) |

| Thêm camera 1 chạm | Cài đặt nhanh loại xe / đường / khu vực | Điện thoại |
| --- | --- | --- |
| ![add](img/add_camera.png) | ![settings](img/settings.png) | ![phone](img/phone.png) |

*(Ảnh chụp từ `tools/ui_preview.py`: engine thật chạy trên tuyến demo, video là ảnh giả.)*
Vòng giới hạn lớn kèm **nguồn** (chấm xanh dương: camera · xanh lá: CSDL · xám: mặc định); số tốc độ đổi màu theo mức
quá tốc độ; danh sách "phía trước" có thanh khoảng cách; điểm cảnh báo vẽ trên bản đồ (điểm tự học có viền đứt nét).

## 6. Kiểm thử và kết quả

### 6.1 Unit test – 80 test (`pytest -q`), tất cả đạt

| Nhóm | Nội dung chính |
| --- | --- |
| SpeedLimitResolver (15) | 12 tổ hợp bảng TT 38/2024; thứ tự camera > CSDL > mặc định; quy tắc 150 m; DP.127; R.420/R.421; rẽ ≥ 60°; giữ tối đa 3 km; trần xe gắn máy |
| Truy vấn hành lang (2) | điểm phía trước / lệch 20° (giữ) · lệch 40°, phía sau, xa 520 m, ngược chiều, vuông góc (loại) · sắp xếp theo khoảng cách · quanh hướng Bắc 355°/5° |
| Gộp điểm tự học (2) | gộp trong 30 m, vị trí trung bình trọng số, độ tin cậy 0,5 → 0,75 → 0,875; > 30 m, ngược chiều, khác loại → điểm mới; biển đổi giá trị; camera xác nhận điểm OSM |
| Quá tốc độ (1) | 3 mức, giữ 1,5 s, trễ 1 km/h, cooldown, đổi giới hạn |
| Engine (5) | mốc 500/200 m mỗi mốc một lần, gộp biển + camera, cập nhật giới hạn khi đi qua, bỏ mốc quá gần, **tự học lượt 1 → báo trước lượt 2**, R.421 trong CSDL, nút 1 chạm |
| Hình học, câu đọc, OSM, nhập/xuất, API web, mô phỏng (8) | góc/vị trí tương đối; câu đọc và ánh xạ biển → loại điểm; ước lượng vị trí biển từ khung bao; phân tích maxspeed/direction/oneway; CSV & GeoJSON khứ hồi, lưu file + meta; các API `/api/points*`; chạy trọn kịch bản demo 2 lượt |
| GPS (7) | gói lệnh u-blox (5 Hz, tắt câu thừa, đổi baud, chế độ ô tô) khớp chuỗi chuẩn; tự dò cổng/baud theo Pi 4 / Pi 5; đo tần số cập nhật; nhận loại Pi và áp cấu hình Pi 4 |
| Phần v1 (40) | đọc số, polyline, dẫn đường, NMEA, biển báo, đèn, va chạm |

### 6.2 Mô phỏng toàn tuyến demo

`python tools/simulate_drive.py` – tuyến 1,3 km ở Quận 1 với 8 điểm mẫu (biển 40, camera phạt nguội, một camera **chiều
ngược lại**, trường học + biển 30, DP.127, camera giám sát, biển cấm đỗ). Trích kết quả lượt 1 (bỏ các câu chỉ đường):

```text
  0.0s    0m 38km/h [≤50 Mặc định TT 38/2024] Phía trước hai trăm năm mươi mét có biển hạn chế tốc độ bốn mươi
  0.0s    0m 38km/h [≤50 Mặc định TT 38/2024] Phía trước bốn trăm năm mươi mét có camera phạt nguội, tốc độ tối đa bốn mươi
 23.8s  251m 38km/h [≤40 CSDL · dữ liệu mẫu ] Phía trước hai trăm mét có camera phạt nguội, tốc độ tối đa bốn mươi
 26.4s  283m 47km/h [≤40 CSDL · dữ liệu mẫu ] Bạn đã chạy quá tốc độ. Tốc độ tối đa bốn mươi
 34.0s  382m 53km/h [≤40 CSDL · dữ liệu mẫu ] 🔔 Quá tốc độ! Giảm tốc độ ngay. Tốc độ tối đa bốn mươi
 48.6s  566m 39km/h [≤50 Mặc định TT 38/2024] Phía trước một trăm mét có trường học, chú ý giảm tốc độ, có biển hạn chế tốc độ ba mươi
 60.8s  714m 45km/h [≤30 CSDL · dữ liệu mẫu ] 🔔 Quá tốc độ! Giảm tốc độ ngay. Tốc độ tối đa ba mươi
 91.4s 1041m 45km/h [≤50 Mặc định TT 38/2024] Chú ý, đường người đi bộ cắt ngang
 91.4s 1041m  📷 camera xác nhận W.224 – tự học: điểm #9 new (1 lần, tin cậy 0.5)
```

Lượt 2 trên cùng tuyến:

```text
197.2s  566m 39km/h [≤50 Mặc định TT 38/2024] Phía trước năm trăm mét có biển đường người đi bộ cắt ngang
223.8s  854m 34km/h [≤30 CSDL · dữ liệu mẫu ] Phía trước hai trăm mét có biển đường người đi bộ cắt ngang
240.0s 1041m  📷 camera xác nhận W.224 – đã báo trước, không đọc lại; tự học: điểm #9 merged (2 lần, tin cậy 0.75)
```

Nhận xét:
- Ở mét 566 xe rẽ từ Đồng Khởi sang Lê Lợi → giới hạn biển 40 tự hết hiệu lực, về mặc định 50.
- Camera chiều ngược lại không bao giờ được đọc (lọc hướng áp dụng).
- Biển W.224 **không có trong dữ liệu ban đầu**: lượt 1 camera đọc và tự học; lượt 2 được báo trước từ 500 m,
  camera thấy lại không đọc lặp, độ tin cậy 0,5 → 0,75.

### 6.3 Thử nghiệm dữ liệu OSM thật

Khung Quận 1, TP.HCM (10,765–10,785 N; 106,690–106,710 E): Overpass trả về **253 đoạn đường có `maxspeed`** → **312 điểm**
tốc độ theo chiều xe chạy, **0 camera tốc độ**. Nạp lại lần 2: 0 mới, 312 cập nhật (không trùng lặp).
→ OSM đủ làm nền cho biển tốc độ ở nội thành lớn, nhưng gần như chưa có camera phạt nguội ở Việt Nam – khẳng định giá trị
của nút thêm 1 chạm và cơ chế tự học.

### 6.4 Chạy thực tế trên máy phát triển

- `python -m adas.main --source none --gps sim --demo-route`: chạy chế độ chỉ GPS, dashboard nhận trạng thái 5 Hz.
- Chạy với video: YOLO26n NCNN nạp được, luồng thị giác xử lý và ghi video, cảnh báo va chạm tắt theo cấu hình.
- Giọng Piper `vi_VN-vais1000-medium` (piper-tts 1.8.0): câu *"Phía trước ba trăm mét có camera phạt nguội, tốc độ tối
  đa sáu mươi"* (≈ 3 s âm thanh) tổng hợp trong 0,24 s trên PC.

## 7. Đánh giá và hạn chế

| Hạn chế | Ảnh hưởng | Cách giảm nhẹ hiện tại |
| --- | --- | --- |
| Hành lang ±30° là hình nón, không khớp theo đồ thị đường | Có thể báo nhầm điểm trên đường song song cùng chiều; ở khúc cua, điểm có thể ra khỏi nón | Lọc hướng áp dụng ±45°; điểm đã theo dõi chỉ bị bỏ khi cách > 60 m |
| Khoảng cách đọc là đường chim bay | Trên đường cong, khoảng cách thực tế dài hơn | Mốc đọc cách nhau đủ rộng (500/200 m) |
| Độ phủ OSM ở Việt Nam thấp | Nhiều nơi chỉ có tốc độ mặc định | Tự học + nhập tay + nhập file |
| Tự học cần model biển báo VN | Chưa train model thì chỉ học được biển STOP | Notebook Colab trong `training/` |
| Chưa có "bằng chứng phủ định" | Biển đã bị gỡ vẫn được báo | Lệnh `prune` theo độ tin cậy; biển đổi giá trị được cập nhật |
| Hiệu lực biển sau nút giao là heuristic (rẽ ≥ 60°) | Đi thẳng qua nút giao vẫn giữ giới hạn cũ | Giữ tối đa 3 km; gặp biển mới thì cập nhật |
| Bảng mặc định cần đúng văn bản pháp luật hiện hành | Sai lệch nếu luật thay đổi | Tách riêng `data/speed_rules_vn.yaml`, ghi rõ nguồn |

## 8. Hướng phát triển

1. **Map-matching** theo đồ thị đường OSM: tính khoảng cách dọc đường, loại bỏ điểm trên đường song song.
2. **Bằng chứng phủ định:** đi qua biển tự học mà camera không thấy nhiều lần liên tiếp → giảm độ tin cậy, tự xoá.
3. **Chia sẻ CSDL giữa nhiều xe** (máy chủ đồng bộ GeoJSON): biển một xe học được, cả đội xe dùng – hướng tới dữ liệu cộng đồng.
4. Nhận diện **biển phụ** (P.127 theo loại xe, theo làn) và **làn đường** để chọn đúng giới hạn.
5. Tăng tốc bằng Raspberry Pi AI HAT+ (Hailo) để chạy model biển báo ở độ phân giải cao hơn, nhận biển xa hơn.

## 9. Tài liệu tham khảo

1. Bộ Giao thông vận tải, *Thông tư 38/2024/TT-BGTVT quy định về tốc độ và khoảng cách an toàn của xe cơ giới, xe máy
   chuyên dùng tham gia giao thông trên đường bộ*, hiệu lực 01/01/2025.
2. Bộ Giao thông vận tải, *QCVN 41:2019/BGTVT – Quy chuẩn kỹ thuật quốc gia về báo hiệu đường bộ*.
3. OpenStreetMap Wiki – [Key:maxspeed](https://wiki.openstreetmap.org/wiki/Key:maxspeed),
   [Tag:highway=speed_camera](https://wiki.openstreetmap.org/wiki/Tag:highway%3Dspeed_camera),
   [Overpass API](https://wiki.openstreetmap.org/wiki/Overpass_API).
4. Ultralytics – YOLO26, xuất mô hình sang NCNN: <https://docs.ultralytics.com>.
5. Piper TTS và bộ giọng `rhasspy/piper-voices` (giọng `vi_VN-vais1000-medium`, dữ liệu VAIS-1000, CC BY 4.0).
6. Google Maps Platform – Routes API (`computeRoutes`), Maps JavaScript API.
