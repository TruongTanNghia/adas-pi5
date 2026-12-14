# Bộ ảnh test biển báo

77 ảnh, 52 mã biển. Mỗi ảnh đã được xem lại bằng mắt và phải đạt **cả 9 điều kiện thử** với model
của Pi 4 (512x352): 4 cỡ ảnh (xa, gần), ảnh tối, ảnh chói, ảnh mờ, ảnh nghiêng 6 độ, ảnh nhiễu hạt. Điều kiện nào
cũng phải nhận đúng biển và không kèm biển sai nào. Độ tin cậy thấp nhất trong 9 lần của từng ảnh ghi ở `min_conf`.
Các ảnh này không nằm trong phần dữ liệu dùng để train model. Một số ảnh biển tốc độ chụp ở nước ngoài (mặt biển
giống biển Việt Nam).

| Ảnh | Biển |
|---|---|
| 01–18 | P.127 Tốc độ tối đa cho phép 20, 30, 40, 50, 60, 70, 80, 90, 100, 110 km/h |
| 19 | DP.127 Hết tốc độ tối đa cho phép |
| 20 | DP.135 Hết tất cả các lệnh cấm |
| 21–22 | P.130 Cấm dừng xe và đỗ xe |
| 23–24 | P.131a Cấm đỗ xe |
| 25 | P.131b Cấm đỗ xe vào những ngày lẻ |
| 26 | P.131c Cấm đỗ xe vào những ngày chẵn |
| 27 | P.123a Cấm rẽ trái |
| 28–29 | P.123b Cấm rẽ phải |
| 30–31 | P.124a Cấm quay đầu xe |
| 32 | P.103c Cấm xe ô tô rẽ trái |
| 33 | P.103b Cấm xe ô tô rẽ phải |
| 34 | P.124b Cấm xe ô tô quay đầu |
| 35 | P.124e Cấm xe ô tô rẽ trái và quay đầu xe |
| 36 | P.139 Cấm đi thẳng và rẽ phải |
| 37 | P.137 Cấm rẽ trái và rẽ phải |
| 38 | P.102 Cấm đi ngược chiều |
| 39–40 | R.122 Dừng lại |
| 41 | P.125 Cấm vượt |
| 42 | P.128 Cấm sử dụng còi |
| 43 | P.103a Cấm xe ô tô |
| 44 | P.106a Cấm xe ô tô tải |
| 45 | P.104 Cấm xe mô tô |
| 46 | Cấm xe hai bánh và ba bánh |
| 47 | R.420 Bắt đầu khu đông dân cư |
| 48 | R.421 Hết khu đông dân cư |
| 49–50 | W.224 Đường người đi bộ cắt ngang |
| 51–52 | W.225 Trẻ em |
| 53 | W.209 Giao nhau có tín hiệu đèn |
| 54 | W.222a Đường trơn |
| 55 | W.245a Đi chậm |
| 56 | W.233 Nguy hiểm khác |
| 57 | W.244 Đoạn đường hay xảy ra tai nạn |
| 58 | W.201a Chỗ ngoặt nguy hiểm vòng bên trái |
| 59 | W.201b Chỗ ngoặt nguy hiểm vòng bên phải |
| 60 | W.202 Nhiều chỗ ngoặt nguy hiểm liên tiếp |
| 61 | W.205 Đường giao nhau |
| 62 | W.210 Giao nhau với đường sắt có rào chắn |
| 63 | Dốc nguy hiểm |
| 64 | W.214 Cầu hẹp |
| 65 | W.203a Đường bị hẹp cả hai bên |
| 66 | W.203c Đường bị hẹp về phía phải |
| 67 | W.235 Đường đôi |
| 68 | W.239b Chiều cao tĩnh không thực tế |
| 69 | R.302b Hướng phải đi vòng sang trái |
| 70–71 | R.301 Hướng đi phải theo |
| 72 | R.303 Nơi giao nhau chạy theo vòng xuyến |
| 73 | I.407a Đường một chiều |
| 74 | I.409 Chỗ quay xe |
| 75 | I.408 Nơi đỗ xe |
| 76 | I.434a Bến xe buýt |
| 77 | I.423b Đường người đi bộ sang ngang |

Chưa có ảnh nào đạt cả 9 điều kiện cho các biển: đường có camera giám sát, gồ giảm tốc, bệnh viện, công trường,
cấm xe tải và xe khách, đi vòng sang phải (R.302a). Model vẫn nhận các biển này nhưng kém chắc hơn.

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
