# Model biển báo giao thông Việt Nam (82 lớp) – bản NCNN

| | |
|---|---|
| Nguồn | Hugging Face [`star092304/traffic-sign-detection-vietnam-yolo`](https://huggingface.co/star092304/traffic-sign-detection-vietnam-yolo) (file `best.pt`) |
| Tác giả | star092304 |
| Giấy phép model | **Apache-2.0** ([nội dung](https://www.apache.org/licenses/LICENSE-2.0)) |
| Dữ liệu train | [`star092304/Traffic-sign-detection-VietNam`](https://huggingface.co/datasets/star092304/Traffic-sign-detection-VietNam) – **CC-BY-4.0** |
| Kiến trúc | YOLO11s, 82 lớp, train 640×640, 50 epoch |
| Thay đổi trong dự án này | chỉ chuyển định dạng sang NCNN (trọng số fp16) bằng `tools/export_models.py --half`; không train lại |

Hai bản kèm trong repo:

| Thư mục | Ảnh vào | Dùng cho |
|---|---|---|
| `models/signs_ncnn_model` | 640×640 | mặc định (Pi 5) |
| `models/signs_512x352_ncnn_model` | 512×352 (rộng × cao) | Pi 4 (`profiles.pi4`) – đúng tỉ lệ vùng tìm biển nên không phí điểm ảnh cho viền đệm |

## Kết quả tự kiểm tra (40 ảnh ngẫu nhiên tập test của bộ dữ liệu, 72 biển, ngưỡng conf 0.5, IoU 0.5)

| Bản | Recall | Precision | Ghi chú |
|---|---|---|---|
| `best.pt` gốc (Ultralytics) | 0.931 | 0.971 | |
| NCNN 640 (chạy bằng `ncnn` trực tiếp – `adas/detector.py: NcnnDetector`) | 0.931 | 0.971 | trùng khung với bản gốc 69/69 |

Tác giả công bố trên tập test đầy đủ: mAP50 0.981, mAP50-95 0.836. Ảnh trong bộ dữ liệu cùng nguồn với
ảnh train nên ngoài đường thật (góc camera, ánh sáng, khoảng cách khác) độ chính xác sẽ thấp hơn – nên
quay thêm ảnh từ chính camera trên xe để train tiếp (xem `training/README.md`).

## Ánh xạ tên lớp -> mã biển QCVN

Tên lớp tiếng Anh được chuyển sang mã QCVN 41:2019 trong `data/signs_vi.yaml` (mục `aliases`), ví dụ
`Speed limit 60km/h` → P.127 (60), `End of 50km/h speed limit` → DP.127 (hết hạn chế),
`Residential area` / `sparsely populated area` → R.420 / R.421 (đổi tốc độ mặc định theo TT 38/2024),
`Road with Surveillance Camera` → điểm camera giám sát tự học vào CSDL. `Green Light` / `Red Light` là
trạng thái đèn, không phải biển – được bỏ qua.

## Vì sao Pi 4 dùng ảnh vào 512×352

Vùng tìm biển của camera 1280×720 là 832×540 điểm ảnh. Ép vào ô vuông 416×416 phải thu nhỏ một nửa và bỏ phí khoảng
35% diện tích cho viền xám. Ô 512×352 tốn cùng lượng tính toán nhưng biển to hơn 23%. Đo trên cả tập test
(1017 ảnh, đặt vào khung camera ở 3 khoảng cách, ngưỡng 0,5, IoU ≥ 0,4):

| Ảnh vào | Nhận đúng | Biển 15–20 px trên khung camera | Biển 20–25 px | Số lần nhầm loại | Báo thừa |
|---|---|---|---|---|---|
| 416×416 (cũ) | 50,6% | 44% | 59% | 115 | 65 |
| **512×352** | **61,4%** | **70%** | **78%** | **80** | 90 |
| 640×416 (chậm hơn ~1,5 lần) | 71,0% | 86% | 88% | 49 | 93 |

Tỉ lệ chung thấp vì phép đo cố ý gồm rất nhiều biển ở xa (dưới 15 px); biển từ 25 px trở lên đạt 91–99%.

## Nhãn sai trong bộ dữ liệu gốc

Xem lại ảnh của cả 82 lớp thì thấy một số lớp bị gán lẫn hai loại biển, nên model đọc sai dù độ tin cậy cao. Các số
đo ở trên chấm theo nhãn gốc nên không thấy những lỗi này. Chương trình sửa sau model, không huấn luyện lại:

- `adas/sign_check.py`: 60 ghi là 80, 40 ghi là 10 (nhìn nét chữ số); cấm rẽ phải ghi là cấm rẽ trái, cả loại dành cho
  ô tô (nhìn mũi tên); cấm ô tô rẽ phải ghi là "đường hẹp hai bên", ngoặt phải ghi là "cấm rẽ phải", mũi tên xanh ghi là
  "hết mọi lệnh cấm" (nhìn màu nền).
- `data/signs_vi.yaml`: "Turn Right Only" là R.302a, "Pedestrian Lane" là I.423b; "Steep ascent" (lẫn dốc lên / xuống),
  "Double curve" (lẫn hai chiều), "Obstacle" (lẫn Đi chậm) dùng tên chung.

Đo trên ảnh biển 40 / 60 / 80 chụp gần, số đúng xác định bằng mắt, 5 cỡ từ 28 đến 90 px: số lần đọc sai giảm từ
101 xuống 37, đọc đúng tăng từ 146 lên 209.
