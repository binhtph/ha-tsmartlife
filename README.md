# Toshiba TSmartLife cho Home Assistant

Bản thử nghiệm 0.1.8 dành cho tủ lạnh Toshiba loại CA, tập trung vào model 310A0792. Cần Home Assistant Core 2026.12 trở lên, midea-lan 2026.12.0 và tài khoản TSmartLife đã liên kết tủ. Tích hợp chỉ đọc và cập nhật mỗi 30 phút.

## Nâng cấp từ 0.1.7

Trong HACS, tải lại nhánh `main` rồi khởi động lại Home Assistant. Giữ cấu hình tài khoản và các cảm biến hiện có. Nếu đã bật báo cáo, mở thiết bị để xem **Energy this week**, **Energy last week** và **Door openings this week**. Không cần chạy **Analyze energy plugin** để nhận báo cáo.

Trên 310A0792, yêu cầu tới `/bx/v1/api/plugin/getEnergyStatisticsRep` với `applianceId` dạng chuỗi và số nguyên `type: 1` đã trả thống kê tuần. Yêu cầu bỏ trường `week`. Tổng tuần khớp kWh trong ứng dụng trên thiết bị đã thử. Số chia mặc định là 1, cấu hình đã lưu từ 0.1.7 được giữ nguyên. Chưa kiểm chứng số liệu bằng công tơ độc lập.

| Cảm biến | Nguồn và giới hạn |
|---|---|
| Energy this week | `this_week_statistics`. Kiểm tra cùng ngày bắt đầu tuần trên ứng dụng. |
| Energy last week | `last_week_statistics`. Giá trị của tuần đã kết thúc, chỉ dùng để so sánh. |
| Door openings this week | `this_week_doorOpenCount`, tính cả trường hợp 0 lượt. |
| Door open time this week | `this_week_doorOpenTime` quy đổi sang giây sau khi xác nhận đơn vị. |
| Energy this month / year | Thử `type: 2` và `type: 3` sau khi đọc được tổng tuần. Chỉ hiển thị khi có đúng tên kỳ, chẳng hạn `this_month_statistics` hoặc `this_year_statistics`. |
| Energy today | Chỉ lấy tổng ghi rõ hôm nay hoặc bản ghi đúng ngày địa phương của Home Assistant. Bỏ qua mảng không có ngày và các giá trị xung đột. |

Báo cáo tháng và năm **chưa được xác nhận trên tủ thực**. Khi cloud không ghi đơn vị, bản thử nghiệm áp dụng hệ số tuần cho các trường thống kê cùng định dạng. Kiểm tra từng kỳ trên ứng dụng trước khi dùng. Không cộng các tổng ngày, tuần, tháng, năm hoặc Powercalc cho cùng một tủ vào cùng phép tính.

## Cấu hình báo cáo trên 310A0792

Mở **Settings → Devices & services → Toshiba TSmartLife → Configure**.

- **Lũy kế tuần** có thể để trống. Nếu cần hiệu chỉnh, nhập số kWh ở thẻ **Tuần** khi hai bên cùng kỳ và đã đồng bộ. Chỉ lưu số chia nếu đúng một trong các hệ số 1, 10, 100, 1000 khớp với sai số làm tròn tối đa 0,05 kWh. Có thể đặt lại về 1.
- **Chênh lệch thời gian mở cửa** lấy từ **TSmartLife → Thống kê điện tiêu thụ → Tuần → Xu hướng**. Nhập số phút chênh lệch dương giữa tuần này và tuần trước, dù ứng dụng báo tăng hay giảm. Không nhập tổng số phút hoặc số lượt. Nếu chênh lệch dưới 0,1 phút, hãy chờ số liệu mới. Có thể dùng dấu phẩy hoặc dấu chấm. Tích hợp so sánh với độ chênh của hai trường `doorOpenTime` rồi lưu đơn vị khi chỉ có một cách quy đổi phù hợp. Kiểm tra lại sau khi dữ liệu thay đổi, xóa đơn vị nếu số liệu không còn khớp.
- **Thử đọc thêm báo cáo tháng và năm** mặc định bật. Có thể tắt để chỉ truy vấn tuần. Mỗi kỳ gửi tối đa một yêu cầu trong mỗi lượt cập nhật. Nếu một báo cáo bổ sung bị từ chối hoặc sai định dạng, tích hợp dừng thử kỳ đó đến khi tải lại. Xem `month_report_status` và `year_report_status` trong **Energy report status**, hoặc `data.period_reports` trong **Download diagnostics**.

## Phân tích plugin theo model

Mở thiết bị Toshiba TSmartLife → Diagnostic → **Analyze energy plugin** (Phân tích plugin điện năng) → Press. Chờ thuộc tính `analysis_status` chuyển khỏi `running`, rồi chọn **Download diagnostics** trước khi khởi động lại HA. Kết quả trong `data.plugin_analysis` chỉ lưu trong bộ nhớ của phiên tích hợp.

Nút dùng tài khoản đã đăng nhập để tra gói plugin theo mã model qua phương thức của midea-lan. HA chỉ tải gói HTTPS từ miền cho phép, đọc tĩnh nội dung văn bản trong ZIP tại máy và lọc tên đường dẫn, tham số gần đó cùng tên trường liên quan đến điện năng. Mã plugin không được chạy. Không tự gọi các API tìm thấy. Hãy kiểm tra kết quả trước khi chia sẻ.

`candidates` là các tên cần xác minh, `no_matches` là chưa tìm thấy tên hữu ích, `no_plugin` là dịch vụ chưa trả gói, `untrusted_download` là liên kết nằm ngoài phạm vi cho phép, `unreadable_archive` là tệp không đọc được. Nếu phân tích thất bại, gửi riêng phần `plugin_analysis` để chẩn đoán.

Trên tủ 310A0792 đã thử, cloud nhận diện thiết bị online, truy vấn nhiệt độ trả về `no_reply` với mã `9999`. Khi thiếu nhiệt độ cloud, cảm biến tự theo dõi thay đổi của `sensor.<appliance_id>_<zone>_actual_temp` cùng tủ do Midea AC LAN cung cấp theo tên mặc định. Xem thuộc tính `temperature_source` để biết nguồn đang dùng.

### Chẩn đoán

Trên 310A0792, đường dẫn thiếu tiền tố `/bx` trả mã 40404. Khi có tiền tố, gửi mỗi `applianceId` nhận mã 10001 và gửi thêm `type: "week"` nhận mã 10004. Bản 0.1.6 nhận báo cáo tuần khi dùng `type: 1` nhưng chưa nhận diện được trường tổng. Từ 0.1.7, các số gốc hiển thị trong HA. Tệp chẩn đoán chỉ chứa tên các trường tuần, kiểu dữ liệu và số chia đã lưu.

Xem các trường sau trong `data` của tệp chẩn đoán.

- `report_type_trial` cho biết giá trị thử nghiệm đã dùng. `report_error_hints` chứa nhãn từ khóa trong thông báo lỗi. `no_message` nghĩa là không tìm thấy thông báo trong các trường đã kiểm tra, `unclassified` nghĩa là không nhận diện được từ khóa. Tích hợp bỏ nội dung gốc.
- `plugin_analysis.report_objects` nhóm các trường theo từng đối tượng JavaScript đơn giản. `argument` gợi ý đối số trực tiếp, `variable_candidate` là biến có thể đã được truyền vào hàm và `nearby` chỉ cho biết vị trí gần nhau. `expression` nghĩa là chưa xác định được giá trị. Phân tích tĩnh có thể bỏ sót tham số hoặc ghép nhầm trường.
- `plugin_analysis.report_expressions` mô tả cách tạo tham số, các phép gán và so sánh có thể liên quan. `v0`, `v1` là tên thay thế trong từng mục. `plugin_analysis.report_calls` liệt kê một số đối số đầu tiên có thể liên quan đến kỳ thống kê. Không dùng các biểu thức này để gửi lệnh.
- Mã `report_code` bằng `"0"` vẫn có thể đi kèm `unrecognized` khi thiếu thông tin để giải mã. Xem `response_shape` để biết kiểu dữ liệu, nhãn kỳ và đơn vị đã nhận diện. Đối chiếu `received_fields` và số kWh cùng kỳ trên ứng dụng trước khi sử dụng kết quả.

## Cài đặt

1. Thêm `https://github.com/binhtph/ha-tsmartlife` vào **HACS → Custom repositories**, chọn **Integration**, tải Toshiba TSmartLife. Hoặc chép thư mục `custom_components/tsmartlife` vào `/config/custom_components/` để có tệp `/config/custom_components/tsmartlife/manifest.json`.
2. Khởi động lại Home Assistant. Vào **Settings → Devices & services → Add integration → Toshiba TSmartLife**.
3. Nhập thông tin TSmartLife trong giao diện Home Assistant. HA lưu tài khoản và mật khẩu trong config entry để gia hạn phiên. Bảo vệ bản sao lưu và chỉ chia sẻ dữ liệu chẩn đoán đã kiểm tra.
4. Chọn tủ và bật **Thử đọc thống kê điện năng từ cloud**. Nếu bỏ chọn, tích hợp chỉ theo dõi trạng thái kết nối và thử đọc nhiệt độ ba ngăn bằng truy vấn CA 03/00.

## Đối chiếu báo cáo

Xem cảm biến **Trạng thái báo cáo điện năng** và thuộc tính `report_code`, `received_fields`, `temperature_query`. Cảm biến kết nối phản ánh trạng thái trong danh sách thiết bị của cloud. Nhiệt độ cần có phản hồi đồng bộ cho truy vấn trạng thái.

| Trạng thái | Ý nghĩa |
|---|---|
| available | Đã đọc được ít nhất một tổng điện năng kèm đơn vị hoặc đã quy đổi theo hệ số xác nhận. Đối chiếu đúng kỳ trên ứng dụng trước khi dùng với Energy Dashboard. |
| needs_confirmation | Có thống kê tuần, cần đối chiếu số kWh của ứng dụng trong Configure. Tích hợp tiếp tục cập nhật. |
| rejected, unrecognized | Cloud từ chối hoặc định dạng chưa hỗ trợ. Tích hợp tạm dừng yêu cầu báo cáo tới khi bạn tải lại tích hợp. |
| route_unavailable | Mã 40404, có khả năng gateway chưa hỗ trợ đường dẫn báo cáo. Tích hợp tạm dừng truy vấn báo cáo cho đến khi tải lại. |
| empty, connection_error | Thiếu dữ liệu hoặc yêu cầu thất bại. Tích hợp thử lại ở kỳ tiếp theo. |
| disabled | Đã tắt tính năng thử nghiệm khi cài đặt. |

Các trường chưa có dữ liệu hiển thị unavailable. Cảm biến số lượt và số giây mở cửa chỉ hoạt động nếu báo cáo hợp lệ trả về các trường tương ứng. Các giá trị được đọc từ cloud, không sử dụng số ước tính Powercalc. Chưa có chức năng tự động chốt số Powercalc.

Trong **Settings → Devices & services → Toshiba TSmartLife**, chọn **⋮ → Download diagnostics**. Khi báo lỗi, cung cấp phiên bản HA, mã báo cáo, các nhãn chẩn đoán và phần `response_shape`. Giữ riêng mật khẩu, token, số serial và mã thiết bị.

## Development

Run `python -m unittest discover -s tests -v` with `midea-lan==2026.12.0`. On Linux with Python 3.14 and Home Assistant 2026.12.2, run `python tests/ha_smoke.py` for a temporary HA instance with mocked cloud calls. The example response fields in the tests are synthetic. See [midea-lan](https://github.com/wuwentao/midea-lan) for the underlying cloud and CA clients.
