# Train model nhận diện biển báo Việt Nam

Repo đã **kèm sẵn** một model biển báo Việt Nam train sẵn (YOLO11s, 82 lớp – xem
`models/signs_ncnn_model/MODEL_CARD.md`). Hướng dẫn dưới đây dùng khi muốn **train lại / train tiếp** (thêm ảnh quay
từ camera trên xe, thêm lớp biển) – **train trên PC có GPU hoặc Google Colab**, rồi chép kết quả
(`signs_ncnn_model`) sang Pi. Có thể train tiếp từ `best.pt` của model kèm sẵn thay vì từ đầu.

## 1. Chọn bộ dữ liệu

Tải ở định dạng **YOLO** (Roboflow: *Download Dataset → YOLOv8/YOLO26*, sẽ có `data.yaml` + `images/` + `labels/`).

| Bộ dữ liệu | Ghi chú |
|---|---|
| Roboflow Universe – *Recognize-Vietnamese-Traffic-Signs* (leduyuit / levduy) | ~73 lớp đặt tên theo mã QCVN (`P-102`, `P-127`, `DP-135`…) → **map tự động** với `data/signs_vi.yaml`. Nên dùng. |
| Roboflow Universe – *Vietnamese Traffic Signs Detection*, *VietnamTrafficSign*, *Vietnam-Traffic-Sign-Detection* | Nhiều bộ cỡ 700 – 4.700 ảnh, tên lớp tiếng Anh → map qua `aliases`/`keywords`. |
| Zalo AI Challenge 2020 – Traffic Sign Detection | 7 nhóm (cấm ngược chiều, cấm dừng đỗ, cấm rẽ, giới hạn tốc độ, cấm khác, nguy hiểm, hiệu lệnh) – ổn định nhưng không đọc được số tốc độ. |

Mẹo: **gộp thêm ảnh tự quay bằng chính camera trên xe** (vài trăm khung, gán nhãn bằng Roboflow / CVAT /
Label Studio) – tăng độ chính xác thực tế nhiều nhất. Nếu muốn đọc đúng giá trị tốc độ, đặt tên lớp có số:
`P.127-40`, `P.127-50`, `P.127-60`… (chương trình tự tách số).

## 2. Kiểm tra tên lớp trước khi train

```bash
python training/train_signs.py --data /duong/dan/data.yaml --check-only
```
Lớp nào hiện ❓ thì thêm vào `data/signs_vi.yaml` (mục `signs` hoặc `aliases`) để chương trình biết đọc là gì.

## 3. Train

**Trên PC có GPU NVIDIA:**
```bash
pip install ultralytics
python training/train_signs.py --data /duong/dan/data.yaml --epochs 120 --device 0
```
**Trên Google Colab (miễn phí):** mở `training/train_signs_colab.ipynb`, chọn *Runtime → GPU*, chạy lần lượt.

Các tham số đã chỉnh sẵn cho biển báo:
- `fliplr=0` – **không lật ngang** (lật sẽ biến "cấm rẽ trái" thành "cấm rẽ phải").
- `hsv_h` nhỏ – màu đỏ/xanh/vàng là đặc trưng của nhóm biển, không được đổi sắc độ nhiều.
- `imgsz=640` – biển nhỏ; lúc chạy chương trình chỉ cắt vùng nửa phải/phía trên khung hình (`signs.roi`)
  rồi mới đưa vào model nên độ phân giải hiệu dụng cao hơn.

## 4. Đưa lên Pi

Script tự xuất NCNN vào `models/signs_ncnn_model`. Chép nguyên thư mục đó sang Pi:
```bash
scp -r models/signs_ncnn_model pi@<ip-pi>:~/adas-pi5/models/
```
Khởi động lại chương trình – log sẽ báo `Đã nạp model .../signs_ncnn_model`.
Đo tốc độ: `python tools/benchmark.py` (YOLO26n NCNN trên Pi 5 cỡ 60–90 ms/ảnh 640).

## 5. Nếu cần nhanh hơn
- Giảm `models.signs.imgsz` xuống 480 (export lại với `--imgsz 480`).
- Tăng `every_n_frames` lên 3.
- Lắp **Raspberry Pi AI HAT+ (Hailo)**: chuyển model sang `.hef` bằng Hailo Dataflow Compiler,
  đạt 30+ FPS cho cả hai model (cần viết thêm backend Hailo cho `adas/detector.py`).
