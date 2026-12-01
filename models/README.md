# models/

| Thư mục / file | Nội dung | Có sẵn trong repo? |
| --- | --- | --- |
| `yolo26n_ncnn_model/` | YOLO26n (COCO, NCNN, imgsz 416): người, xe, động vật, **đèn giao thông**, biển STOP | ✅ |
| `yolo26n_320_ncnn_model/` | Cùng model, xuất ở imgsz 320 – nhanh hơn ~35%, tự dùng trên **Raspberry Pi 4** (`profiles.pi4`) | ✅ |
| `yolo26n.pt` | Bản gốc PyTorch của YOLO26n – để xuất lại NCNN với imgsz khác mà không cần mạng: `python tools/export_models.py --imgsz 320` | ✅ |
| `voices/vi_VN-vais1000-medium.onnx` (+ `.onnx.json`) | Giọng đọc tiếng Việt Piper (offline, cần `piper-tts >= 1.5`) | ✅ |
| `signs_ncnn_model/` | **Model biển báo Việt Nam** – tự train theo [`training/README.md`](../training/README.md) (có notebook Colab) rồi chép vào đây | ❌ cần train |

Khi chưa có `signs_ncnn_model`, chương trình vẫn chạy: cảnh báo tốc độ/camera phạt nguội lấy từ CSDL điểm
(OSM, nhập tay, dữ liệu mẫu) và tốc độ mặc định TT 38/2024; camera chỉ nhận được biển STOP (lớp COCO),
nên phần **tự học bản đồ biển báo** chỉ hoạt động đầy đủ sau khi có model biển báo.

## Giấy phép

- YOLO26n – Ultralytics, **AGPL-3.0** (dùng thương mại đóng mã nguồn cần giấy phép Enterprise).
- Giọng `vi_VN-vais1000-medium` – dự án Piper (rhasspy/piper-voices), huấn luyện trên bộ dữ liệu
  VAIS-1000 theo giấy phép **CC BY 4.0** – xem `voices/MODEL_CARD.md`.
