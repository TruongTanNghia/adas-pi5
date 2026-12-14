# models/

| Thư mục / file | Nội dung | Có sẵn trong repo? |
| --- | --- | --- |
| `yolo26n_ncnn_model/` | YOLO26n (COCO, NCNN, imgsz 416): người, xe, động vật, **đèn giao thông**, biển STOP | ✅ |
| `yolo26n_320_ncnn_model/` | Cùng model, xuất ở imgsz 320 – nhanh hơn ~35%, tự dùng trên **Raspberry Pi 4** (`profiles.pi4`) | ✅ |
| `yolo26n.pt` | Bản gốc PyTorch của YOLO26n – để xuất lại NCNN với imgsz khác mà không cần mạng: `python tools/export_models.py --imgsz 320` | ✅ |
| `voices/vi_VN-vais1000-medium.onnx` (+ `.onnx.json`) | Giọng đọc tiếng Việt Piper (offline, cần `piper-tts >= 1.5`) | ✅ |
| `signs_ncnn_model/` | **Model biển báo Việt Nam** – YOLO11s 82 lớp (biển tốc độ 10–120, cấm, nguy hiểm, khu đông dân cư, đường có camera giám sát…), lấy từ Hugging Face `star092304/traffic-sign-detection-vietnam-yolo` – xem `MODEL_CARD.md` | ✅ |
| `signs_512x352_ncnn_model/` | Cùng model, ảnh vào 512×352 đúng tỉ lệ vùng tìm biển – tự dùng trên **Raspberry Pi 4** | ✅ |

Model NCNN chạy được cả khi không có PyTorch (Raspberry Pi OS 32-bit) nhờ `adas/detector.py: NcnnDetector`.
Muốn chính xác hơn trên đường thật: train tiếp bằng ảnh quay từ camera trên xe theo
[`training/README.md`](../training/README.md) rồi xuất đè vào `signs_ncnn_model/`
(`python tools/export_models.py --model best.pt --name signs --imgsz 640 --half`).

## Giấy phép

- Model biển báo – star092304, **Apache-2.0**; dữ liệu train **CC-BY-4.0** – xem `signs_ncnn_model/MODEL_CARD.md`.
- YOLO26n – Ultralytics, **AGPL-3.0** (dùng thương mại đóng mã nguồn cần giấy phép Enterprise).
- Giọng `vi_VN-vais1000-medium` – dự án Piper (rhasspy/piper-voices), huấn luyện trên bộ dữ liệu
  VAIS-1000 theo giấy phép **CC BY 4.0** – xem `voices/MODEL_CARD.md`.
