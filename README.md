# Toshiba TSmartLife cho Home Assistant

Bản thử nghiệm 0.1.5 cho tủ lạnh Toshiba loại CA (0xCA), hướng tới model 310A0792. Yêu cầu Home Assistant Core 2026.12 trở lên, thư viện midea-lan 2026.12.0 và tài khoản TSmartLife đã liên kết tủ. Cloud được cập nhật mỗi 30 phút.

Bản 0.1.3 hỗ trợ tải plugin từ liên kết HTTPS thuộc `msmartlife.net` do dịch vụ tra cứu plugin trả về. Nếu thấy `untrusted_download`, kiểm tra thêm `reason` để phân biệt miền, cổng, giao thức và thông tin đăng nhập trong liên kết. Sau khi cập nhật, nhấn lại nút phân tích để lấy kết quả mới.

## Phân tích plugin theo model

Mở thiết bị Toshiba TSmartLife → Diagnostic → **Analyze energy plugin** (Phân tích plugin điện năng) → Press. Chờ thuộc tính `analysis_status` chuyển khỏi `running`, rồi chọn **Download diagnostics** trước khi khởi động lại HA. Kết quả trong `data.plugin_analysis` chỉ lưu trong bộ nhớ của phiên tích hợp.

Nút dùng tài khoản đã đăng nhập để tra gói plugin theo mã model qua phương thức của midea-lan. HA chỉ tải gói HTTPS từ miền cho phép, đọc tĩnh nội dung văn bản trong ZIP tại máy và lọc tên đường dẫn, tham số gần đó cùng tên trường liên quan đến điện năng. Mã plugin không được chạy. Không tự gọi các API tìm thấy. Hãy kiểm tra kết quả trước khi chia sẻ.

`candidates` là các tên cần xác minh, `no_matches` là chưa tìm thấy tên hữu ích, `no_plugin` là dịch vụ chưa trả gói, `untrusted_download` là liên kết nằm ngoài phạm vi cho phép, `unreadable_archive` là tệp không đọc được. Nếu phân tích thất bại, gửi riêng phần `plugin_analysis` để chẩn đoán.

Trên tủ 310A0792 đã thử, cloud nhận diện thiết bị online, truy vấn nhiệt độ trả về `no_reply` với mã `9999`. Khi thiếu nhiệt độ cloud, cảm biến tự theo dõi thay đổi của `sensor.<appliance_id>_<zone>_actual_temp` cùng tủ do Midea AC LAN cung cấp theo tên mặc định. Xem thuộc tính `temperature_source` để biết nguồn đang dùng.

### Thử nghiệm báo cáo điện năng 0.1.5

Chưa xác nhận đọc được kWh thật trên 310A0792. Đường dẫn thiếu tiền tố `/bx` trả mã 40404. Bản 0.1.4 gọi `/bx/v1/api/plugin/getEnergyStatisticsRep` với mỗi `applianceId` và nhận mã 10001, dữ liệu rỗng. Chưa xác định được ý nghĩa mã này. Plugin có các từ `type` và `week` gần hàm thống kê. Khi bật báo cáo cho 310A0792, bản 0.1.5 thử thêm `type: "week"` vào yêu cầu lúc cập nhật cloud. Giá trị và kiểu dữ liệu của tham số này là giả thuyết. Nếu cloud từ chối, tích hợp tạm dừng truy vấn báo cáo tới khi tải lại.

Sau khi cập nhật, khởi động lại HA rồi chạy **Analyze energy plugin** một lần. Nút này chỉ phân tích plugin. Xem các trường sau trong `data` của tệp chẩn đoán.

- `report_type_trial` cho biết giá trị thử nghiệm đã dùng. `report_error_hints` chứa nhãn từ khóa trong thông báo lỗi. `no_message` nghĩa là không tìm thấy thông báo trong các trường đã kiểm tra, `unclassified` nghĩa là không nhận diện được từ khóa. Tích hợp bỏ nội dung gốc.
- `plugin_analysis.report_objects` nhóm các trường theo từng đối tượng JavaScript đơn giản. `argument` gợi ý đối số trực tiếp, `variable_candidate` là biến có thể đã được truyền vào hàm và `nearby` chỉ cho biết vị trí gần nhau. `expression` nghĩa là chưa xác định được giá trị. Phân tích tĩnh có thể bỏ sót tham số hoặc ghép nhầm trường.
- Đối chiếu `report_code`, `response_shape`, `received_fields` và số kWh cùng kỳ trên ứng dụng trước khi sử dụng kết quả.

## Cài đặt

1. Thêm `https://github.com/binhtph/ha-tsmartlife` vào **HACS → Custom repositories**, chọn **Integration**, tải Toshiba TSmartLife. Hoặc chép thư mục `custom_components/tsmartlife` vào `/config/custom_components/` để có tệp `/config/custom_components/tsmartlife/manifest.json`.
2. Khởi động lại Home Assistant. Vào **Settings → Devices & services → Add integration → Toshiba TSmartLife**.
3. Nhập thông tin TSmartLife trong giao diện Home Assistant. HA lưu tài khoản và mật khẩu trong config entry để gia hạn phiên. Bảo vệ bản sao lưu và chỉ chia sẻ dữ liệu chẩn đoán đã kiểm tra.
4. Chọn tủ và bật **Thử đọc thống kê điện năng từ cloud**. Nếu bỏ chọn, tích hợp chỉ theo dõi trạng thái kết nối và thử đọc nhiệt độ ba ngăn bằng truy vấn CA 03/00.

## Đối chiếu báo cáo

Xem cảm biến **Trạng thái báo cáo điện năng** và thuộc tính `report_code`, `received_fields`, `temperature_query`. Cảm biến kết nối phản ánh trạng thái trong danh sách thiết bị của cloud. Nhiệt độ cần có phản hồi đồng bộ cho truy vấn trạng thái.

| Trạng thái | Ý nghĩa |
|---|---|
| available | Đã nhận ít nhất một tổng ngày, tuần, tháng hoặc năm kèm đơn vị Wh hoặc kWh. Đối chiếu đúng kỳ trên ứng dụng trước khi dùng với Energy Dashboard. |
| rejected, unrecognized | Cloud từ chối hoặc định dạng chưa hỗ trợ. Tích hợp tạm dừng yêu cầu báo cáo tới khi bạn tải lại tích hợp. |
| route_unavailable | Mã 40404, có khả năng gateway chưa hỗ trợ đường dẫn báo cáo. Tích hợp tạm dừng truy vấn báo cáo cho đến khi tải lại. |
| empty, connection_error | Thiếu dữ liệu hoặc yêu cầu thất bại. Tích hợp thử lại ở kỳ tiếp theo. |
| disabled | Đã tắt tính năng thử nghiệm khi cài đặt. |

Các trường chưa có dữ liệu hiển thị unavailable. Cảm biến số lượt và số giây mở cửa chỉ hoạt động nếu báo cáo hợp lệ trả về các trường tương ứng. Các giá trị được đọc từ cloud, không sử dụng số ước tính Powercalc. Chưa có chức năng tự động chốt số Powercalc.

Trong **Settings → Devices & services → Toshiba TSmartLife**, chọn **⋮ → Download diagnostics**. Khi báo lỗi, cung cấp phiên bản HA, mã báo cáo, các nhãn chẩn đoán và phần `response_shape`. Giữ riêng mật khẩu, token, số serial và mã thiết bị.

## Development

Run `python -m unittest discover -s tests -v` with `midea-lan==2026.12.0`. On Linux with Python 3.14 and Home Assistant 2026.12.2, run `python tests/ha_smoke.py` for a temporary HA instance with mocked cloud calls. The example response fields in the tests are synthetic. See [midea-lan](https://github.com/wuwentao/midea-lan) for the underlying cloud and CA clients.
