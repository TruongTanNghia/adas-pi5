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
| `models/signs_416_ncnn_model` | 416×416 | Pi 4 (`profiles.pi4`) – nhanh gấp ~2 lần, bỏ sót nhiều hơn |

## Kết quả tự kiểm tra (40 ảnh ngẫu nhiên tập test của bộ dữ liệu, 72 biển, ngưỡng conf 0.5, IoU 0.5)

| Bản | Recall | Precision | Ghi chú |
|---|---|---|---|
| `best.pt` gốc (Ultralytics) | 0.931 | 0.971 | |
| NCNN 640 (chạy bằng `ncnn` trực tiếp – `adas/detector.py: NcnnDetector`) | 0.931 | 0.971 | trùng khung với bản gốc 69/69 |
| NCNN 416 | 0.875 | 0.984 | |

Tác giả công bố trên tập test đầy đủ: mAP50 0.981, mAP50-95 0.836. Ảnh trong bộ dữ liệu cùng nguồn với
ảnh train nên ngoài đường thật (góc camera, ánh sáng, khoảng cách khác) độ chính xác sẽ thấp hơn – nên
quay thêm ảnh từ chính camera trên xe để train tiếp (xem `training/README.md`).

## Ánh xạ tên lớp -> mã biển QCVN

Tên lớp tiếng Anh được chuyển sang mã QCVN 41:2019 trong `data/signs_vi.yaml` (mục `aliases`), ví dụ
`Speed limit 60km/h` → P.127 (60), `End of 50km/h speed limit` → DP.127 (hết hạn chế),
`Residential area` / `sparsely populated area` → R.420 / R.421 (đổi tốc độ mặc định theo TT 38/2024),
`Road with Surveillance Camera` → điểm camera giám sát tự học vào CSDL. `Green Light` / `Red Light` là
trạng thái đèn, không phải biển – được bỏ qua.
