# Bộ ảnh test biển báo

36 ảnh biển báo thật ở Việt Nam, 21 loại biển. Ảnh đã được chọn sao cho **model trên Pi 4 (bản 416) nhận đúng
cả 36 ảnh**. Các ảnh này không nằm trong phần dữ liệu dùng để train model.

| Ảnh | Biển |
|---|---|
| 01–02 | P.130 Cấm dừng xe và đỗ xe |
| 03–04 | P.131a Cấm đỗ xe |
| 05 / 06 | P.131b / P.131c Cấm đỗ ngày lẻ / ngày chẵn |
| 07–15 | P.127 Tốc độ tối đa 30, 40, 50, 70, 80, 90 km/h |
| 16 | DP.127 Hết hạn chế tốc độ |
| 17 / 18–19 | P.123a / P.123b Cấm rẽ trái / cấm rẽ phải |
| 20–21 | P.124a Cấm quay đầu |
| 22 | P.125 Cấm vượt |
| 23–24 | P.128 Cấm dùng còi |
| 25–26 | W.224 Người đi bộ cắt ngang |
| 27–28 | W.225 Trẻ em |
| 29 / 30 | R.420 / R.421 Bắt đầu / hết khu đông dân cư |
| 31–32 | W.209 Giao nhau có tín hiệu đèn |
| 33 | DP.135 Hết tất cả lệnh cấm |
| 34 | Đường có camera giám sát |
| 35–36 | R.122 Dừng lại (STOP) |

Danh sách đầy đủ (biển đúng của từng ảnh) nằm trong `_manifest.json`.

## Cách thử trước camera

1. Mở ảnh **toàn màn hình, xoay ngang** trên điện thoại hoặc máy tính bảng. Tắt chế độ tự giảm độ sáng.
2. Đặt màn hình cách camera khoảng **25–50 cm**, ở **phía trên, bên phải** khung hình. Chương trình chỉ tìm
   biển ở vùng này, vì biển ở Việt Nam đặt bên lề phải; trên thẻ Camera, vùng này có khung viền.
3. **Giữ yên 3–5 giây.** Trên Pi 4, mỗi lần nhận biển mất khoảng 1 giây, và biển phải được thấy 2 trong 3 lần
   liên tiếp thì mới được xác nhận và đọc.
4. Đổi sang biển khác thì chờ vài giây. Cùng một biển chỉ đọc lại sau 30 giây.

**Không cầm ảnh sát camera.** Model được train bằng ảnh camera hành trình, nên biển trong ảnh train nhỏ, nằm ở
lề đường. Khi biển chiếm gần hết khung hình, model thường không nhận ra, nhất là biển cấm dừng / cấm đỗ.
Biển tốc độ thì vẫn hay nhận được ở cỡ to, nên dễ tưởng nhầm là model không biết biển cấm đỗ.

## Thử không cần camera

```bash
python tools/test_signs.py                      # bộ ảnh này: in biển nhận được + số ảnh nhận đúng
python tools/test_signs.py anh_cua_em/          # thư mục ảnh khác
python tools/test_signs.py --raw khung_camera/  # ảnh là khung hình chụp từ camera / dashcam
```

Mặc định, tool đặt mỗi ảnh vào khung camera 1280x720 với bề ngang 480 px, giống ảnh trên điện thoại cách
camera khoảng 30 cm. Sau đó tool cắt vùng tìm biển rồi chạy đúng model và ngưỡng mà chương trình chính dùng.

## Nguồn ảnh

Ảnh cắt và thu phóng từ tập test/val của bộ dữ liệu
[star092304/Traffic-sign-detection-VietNam](https://huggingface.co/datasets/star092304/Traffic-sign-detection-VietNam)
(giấy phép CC-BY-4.0). Tên ảnh gốc ghi ở trường `source` trong `_manifest.json`.
