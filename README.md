# Toshiba TSmartLife cho Home Assistant

Bản thử nghiệm 0.1.12 dành cho tủ lạnh Toshiba loại CA, tập trung vào model 310A0792. Cần Home Assistant Core 2026.12 trở lên và tài khoản TSmartLife đã liên kết tủ. Home Assistant cài thư viện Python `midea-lan==2026.12.0` cho phần giao tiếp cloud. Có thể chạy độc lập hoặc song song với tích hợp Midea AC LAN.

## Nâng cấp lên 0.1.12

Trong HACS, tải lại nhánh `main` rồi khởi động lại Home Assistant. Giữ nguyên tài khoản và các cảm biến hiện có. Mở **Settings → Devices & services → Toshiba TSmartLife → Configure**. **Dùng Midea AC LAN dự phòng khi cloud thiếu trạng thái** mặc định tắt, kể cả khi nâng cấp. Để so sánh hai tích hợp, giữ tùy chọn này tắt. Nhiệt độ từng lấy từ LAN có thể chuyển thành **Unavailable** nếu cloud chưa có dữ liệu. Việc này không ảnh hưởng đến thiết bị Midea AC LAN.

### Cửa và Entity ID

Hai cửa trên cùng kích hoạt **Refrigerator doors** trên tủ đã thử. Entity ID cũ vẫn có đuôi `_refrigerator_door`. Khi mở riêng từng cửa dưới, cả hai tích hợp đều chưa ghi nhận tín hiệu mở. Điều này chưa xác định được phần cứng bên trong tủ.

Khi đăng ký mới trên 310A0792, **Freezer door** và **Flex zone door** mặc định tắt. Hai trường chẩn đoán **CA · Power consumption high/low** tiếp tục mặc định tắt. HA giữ các Entity ID và lựa chọn bật/tắt đã lưu. Muốn ẩn các trường đã bật từ bản trước, vào **Settings → Devices & services → Entities** và lọc theo Toshiba TSmartLife. Các cảm biến đếm lượt mở, thời gian, nhiệt độ và kWh vẫn hoạt động độc lập.

### Dùng Powercalc chỉ với dữ liệu TSmartLife

**Average power** (W) xuất hiện trên 310A0792 khi bật báo cáo điện. Cloud cung cấp kWh theo kỳ. Công suất này là trung bình tính từ báo cáo, không thể hiện công suất máy nén tức thời. Tích hợp dùng lại báo cáo điện khoảng 30 phút một lần. Việc cập nhật cửa không gọi thêm báo cáo để tính W.

- Khi đủ dữ liệu, lấy tổng kWh hôm qua và hôm nay nhân 1.000 rồi chia cho số giờ từ 0 giờ hôm qua đến lúc lấy báo cáo theo giờ HA. Khoảng dài này giúp giảm dao động do ứng dụng làm tròn kWh. Ví dụ, 1,1 kWh hôm qua và 0,5 kWh đến 12 giờ hôm nay cho 44,44 W trong 36 giờ.
- Nếu thiếu hôm nay, dùng riêng hôm qua. Nếu thiếu hôm qua, dùng kWh tuần trước chia cho 168 giờ rồi nhân 1.000. Thiếu cả hai thì cảm biến báo `unavailable`. Xem cơ sở tính trong `basis`, `energy_kwh`, `window_hours` và `sampled_at`.
- Trong **Powercalc → Configure**, sửa mục **Daily energy** hiện có để giữ ID và lịch sử. Chọn **W**, để trống **On time** cho cả ngày, giữ chu kỳ 60 giây. Chọn **Template**, thay công thức cũ bằng dòng dưới, đổi ID ví dụ theo cảm biến **Average power** trên thiết bị của bạn.

```jinja
{{ states('sensor.tsmartlife_310a0792_1234_average_power') }}
```

Không cần helper đếm cửa, nhiệt độ phòng, giá trị bù hoặc thao tác chốt số. Kiểm tra dashboard và automation khác trước khi ngừng dùng các helper cũ. Powercalc tích lũy lại từ W trung bình nên kWh theo ngày có thể khác app. Dùng một nguồn kWh TSmartLife cho Energy Dashboard, tránh cộng thêm điện năng Powercalc của cùng tủ.

## Kiểm tra nguồn dữ liệu trên 310A0792

- **Cloud status coverage** cho biết mức độ đầy đủ của ba nhiệt độ thực tế, ba nhiệt độ đặt và ba trạng thái cửa. **All 9 core fields** nghĩa là cloud đã trả đủ chín trường trong lượt đọc gần nhất. Xem `missing_core_fields` để biết trường còn thiếu. Các chế độ làm lạnh sâu, làm đông sâu và kỳ nghỉ được theo dõi riêng.
- Xem `data_source` và `status_method` trên từng cảm biến trạng thái. `lua`, `transparent` và `compact` đều là truy vấn qua Internet bằng phiên đăng nhập TSmartLife. Khi bật dự phòng, chỉ những trường còn thiếu mới được lấy từ entity LAN có tên mặc định của cùng tủ. Khi đó `status_method` là `midea_ac_lan` và `data_source` ghi entity cụ thể.
- Trong **Download diagnostics**, xem `data.cloud_status_queries` để biết mã phản hồi, trạng thái và các tên trường hợp lệ của từng truy vấn. `data.field_sources` ghi nguồn theo từng trường. `data.lan_fallback` cho biết có cho phép tham chiếu LAN hay không. **Cloud connection** chỉ phản ánh trạng thái trực tuyến theo danh sách thiết bị.
- Trong **Settings → Devices & services → Entities**, lọc theo **Toshiba TSmartLife** và các entity đã tắt. Các chỉ báo tùy chọn như chế độ thông minh, độ ẩm, chế độ Flex và thời gian mở cửa gốc được tắt mặc định. Các trường phụ có tên bắt đầu bằng **CA ·** chỉ đăng ký khi cloud trả giá trị hợp lệ. Chúng dùng tên trường giao thức và giữ nguyên giá trị khi chưa rõ đơn vị. Không sử dụng các byte tiêu thụ thô để tính kWh. Tích hợp chỉ đọc các trường thiết bị đã biết, bỏ qua dữ liệu tài khoản, đồng hồ, thông tin thực phẩm và các trường lạ.
### Chu kỳ đọc cửa trên 310A0792

Trong **Configure → Chu kỳ đọc trạng thái cloud (giây)**, chọn 15, 30, 60, 120 hoặc 300 giây. Mặc định 300 giây. Nếu đã xác nhận kWh và thời gian cửa, để trống hai ô nhập số và giữ nguyên hai tùy chọn xóa. Cả ba cửa và nhiệt độ dùng chung một lần đọc. Báo cáo điện vẫn cập nhật khoảng 30 phút một lần và ở lượt đầu tiên sang ngày mới theo giờ HA.

- Chỉ dùng chu kỳ ngắn khi truy vấn Lua trả đủ chín trường chính. Khi thiếu trường hoặc phải ghép thêm nguồn khác, chu kỳ là 300 giây. Khi không có trạng thái, tích hợp chờ 30 phút. Trong diagnostics, so sánh `requested_status_poll_seconds` với `status_poll_seconds`.
- 15 giây tạo tối đa khoảng 5.760 lượt hỏi trạng thái theo lịch mỗi ngày, gấp 20 lần mặc định. Nên dùng mức này để thử, rồi tăng khoảng cách nếu không cần cập nhật nhanh. Tủ vẫn có thể mở và đóng giữa hai lần lấy mẫu. Với cảnh báo tức thời, dùng cảm biến LAN đã kiểm chứng hoặc cảm biến cửa riêng.
- Đã kiểm chứng trạng thái mở ngăn mát qua Lua trên một tủ 310A0792. Để kiểm tra hai cửa dưới, đóng các cửa còn lại, mở từng cửa riêng và chạy `homeassistant.update_entity` trên một cảm biến cửa TSmartLife. Kiểm tra cả ba cờ và nguồn dữ liệu. Cloud trả đủ chín trường chưa chứng minh từng cửa có tín hiệu riêng.

### Phạm vi thử nghiệm

Bản 0.1.9 đã đọc được báo cáo điện và số lần mở cửa trên một tủ 310A0792. Truy vấn trạng thái cũ trả mã `9999`. Bản 0.1.10 thử truy vấn chỉ đọc `/v1/device/status/lua/get` với `command.query`, sau đó bổ sung các trường còn thiếu từ phản hồi CA 03/00 qua `/v1/appliance/transparent/send`. Nếu truy vấn CA trả mã `9999`, tích hợp thử lại với bộ tham số rút gọn. Các đường đọc mới cần đối chiếu với tủ thật. Không cài đặt hay chạy mã Lua tải về.

Tham khảo [cách đọc trạng thái MSmartHome](https://github.com/sususweet/midea_auto_cloud/blob/master/custom_components/midea_auto_cloud/core/cloud.py), [tên trường của giao thức CA](https://github.com/wuwentao/midea-lua/blob/main/lua/0xCA/T_0000_CA_21.lua) và [các entity LAN của tủ lạnh](https://github.com/wuwentao/midea_ac_lan/blob/main/doc/CA.md). Đây là các triển khai cộng đồng. Số trường trong giao thức không cho biết có bao nhiêu cảm biến trên từng model.

## Báo cáo điện và mở cửa

Trên 310A0792, yêu cầu tới `/bx/v1/api/plugin/getEnergyStatisticsRep` với `applianceId` dạng chuỗi và số nguyên `type: 1` đã trả thống kê tuần. Yêu cầu bỏ trường `week`. Tổng tuần khớp kWh trong ứng dụng trên thiết bị đã thử. Số chia mặc định là 1, cấu hình đã lưu từ 0.1.7 được giữ nguyên. Chưa kiểm chứng số liệu bằng công tơ độc lập.

| Cảm biến | Nguồn và giới hạn |
|---|---|
| Energy this week | `this_week_statistics`. Kiểm tra cùng ngày bắt đầu tuần trên ứng dụng. |
| Energy last week | `last_week_statistics`. Giá trị của tuần đã kết thúc, chỉ dùng để so sánh. |
| Door openings this week | `this_week_doorOpenCount`, tính cả trường hợp 0 lượt. |
| Door open time this week | `this_week_doorOpenTime` quy đổi sang giây sau khi xác nhận đơn vị. |
| Energy this month | Lấy `this_month_statistics` từ báo cáo tháng (`type: 2`). |
| Energy today | Tìm `reportDate` đúng ngày địa phương của Home Assistant trong `dailyRecord` của tuần hoặc tháng. Kiểm tra tổng từ đầu kỳ để xác định số chia cho `statistics`. Nếu hai báo cáo cho kết quả khác nhau, chờ lần đồng bộ tiếp theo. |
| Energy this year | Với `type: 3` có `yearRecord`, kiểm tra đủ từng tháng từ tháng 1 đến tháng hiện tại, mỗi tháng đúng một lần. Dùng `this_month_statistics` để kiểm tra đơn vị rồi cộng các tháng. |
| Door openings today | Lấy `doorOpenCount` đúng ngày. Thời gian mở cửa trong ngày còn cần đơn vị tuần đã xác nhận và tổng thời gian khớp. |
| Energy yesterday / last month | Lấy ngày liền trước khi nằm trong kỳ đã xác thực và tổng tháng trước từ báo cáo tháng. |
| Door openings | Số lượt mở hôm nay, hôm qua, tuần này, tuần trước, tháng này và tháng trước khi có dữ liệu. |
| Raw door time | Số liệu gốc theo từng kỳ, chưa gán đơn vị. Chỉ quy đổi ngày và tuần sang giây sau khi xác nhận hệ số và kiểm tra tính nhất quán. |

Số kWh ngày, tuần, tháng và năm đã khớp với ứng dụng trên một tủ 310A0792. TSmartLife không nêu phương pháp đo trong báo cáo này. Thuộc tính `measurement_method` giữ giá trị `unknown`. Nếu thiếu dữ liệu hoặc không xác định được đơn vị, cảm biến tương ứng sẽ hiện **Unavailable**. Chỉ chọn một nguồn điện năng cho cùng một tủ trên Energy Dashboard để tránh tính trùng với Powercalc hoặc các kỳ khác.

## Cấu hình báo cáo trên 310A0792

Mở **Settings → Devices & services → Toshiba TSmartLife → Configure**.

- **Lũy kế tuần** có thể để trống. Nếu cần hiệu chỉnh, nhập số kWh ở thẻ **Tuần** khi hai bên cùng kỳ và đã đồng bộ. Chỉ lưu số chia nếu đúng một trong các hệ số 1, 10, 100, 1000 khớp với sai số làm tròn tối đa 0,05 kWh. Có thể đặt lại về 1.
- **Chênh lệch thời gian mở cửa** lấy từ **TSmartLife → Thống kê điện tiêu thụ → Tuần → Xu hướng**. Nhập số phút chênh lệch dương giữa tuần này và tuần trước, dù ứng dụng báo tăng hay giảm. Không nhập tổng số phút hoặc số lượt. Nếu chênh lệch dưới 0,1 phút, hãy chờ số liệu mới. Có thể dùng dấu phẩy hoặc dấu chấm. Tích hợp so sánh với độ chênh của hai trường `doorOpenTime` rồi lưu đơn vị khi chỉ có một cách quy đổi phù hợp. Kiểm tra lại sau khi dữ liệu thay đổi, xóa đơn vị nếu số liệu không còn khớp.
- **Thử đọc thêm báo cáo tháng và năm** mặc định bật. Có thể tắt để chỉ truy vấn tuần. Mỗi kỳ gửi tối đa một yêu cầu trong mỗi lượt cập nhật. Nếu các bản ghi còn thiếu, tích hợp sẽ thử lại vào lượt cập nhật sau. Xem `month_report_status` và `year_report_status` trong **Energy report status**, hoặc `data.period_reports` trong **Download diagnostics**.

## Phân tích plugin theo model

Mở thiết bị Toshiba TSmartLife → Diagnostic → **Analyze energy plugin** (Phân tích plugin điện năng) → Press. Chờ thuộc tính `analysis_status` chuyển khỏi `running`, rồi chọn **Download diagnostics** trước khi khởi động lại HA. Kết quả trong `data.plugin_analysis` chỉ lưu trong bộ nhớ của phiên tích hợp.

Nút dùng tài khoản đã đăng nhập để tra gói plugin theo mã model qua phương thức của midea-lan. HA chỉ tải gói HTTPS từ miền cho phép, đọc tĩnh nội dung văn bản trong ZIP tại máy và lọc tên đường dẫn, tham số gần đó cùng tên trường liên quan đến điện năng. Mã plugin không được chạy. Không tự gọi các API tìm thấy. Hãy kiểm tra kết quả trước khi chia sẻ.

`candidates` là các tên cần xác minh, `no_matches` là chưa tìm thấy tên hữu ích, `no_plugin` là dịch vụ chưa trả gói, `untrusted_download` là liên kết nằm ngoài phạm vi cho phép, `unreadable_archive` là tệp không đọc được. Nếu phân tích thất bại, gửi riêng phần `plugin_analysis` để chẩn đoán.

Danh sách `status_symbols` chỉ cho biết tên trường xuất hiện trong plugin. Đối chiếu `cloud_status_queries` để biết trường cloud thực sự trả về. Không cần chạy **Analyze energy plugin** để đồng bộ cảm biến.

### Chẩn đoán

Trên 310A0792, đường dẫn thiếu tiền tố `/bx` trả mã 40404. Khi có tiền tố, gửi mỗi `applianceId` nhận mã 10001 và gửi thêm `type: "week"` nhận mã 10004. Bản 0.1.6 nhận báo cáo tuần khi dùng `type: 1` nhưng chưa nhận diện được trường tổng. Từ 0.1.7, các số gốc hiển thị trong HA. Tệp chẩn đoán chỉ chứa tên các trường tuần, kiểu dữ liệu và số chia đã lưu.

Xem các trường sau trong `data` của tệp chẩn đoán.

- `records`, `period_reports.month.records` và `period_reports.year.records` ghi kết quả xử lý theo kỳ, không chứa các ngày hay số kWh gốc. Kiểm tra `status`, `row_count`, `date_formats`, `divisor` và `months_present` nếu có. Ví dụ, `unparsed_date` nghĩa là chưa đọc được ngày, `incomplete_year` nghĩa là thiếu tháng và `month_reference_mismatch` nghĩa là số liệu tháng hiện tại chưa khớp.
- `report_type_trial` cho biết giá trị thử nghiệm đã dùng. `report_error_hints` chứa nhãn từ khóa trong thông báo lỗi. `no_message` nghĩa là không tìm thấy thông báo trong các trường đã kiểm tra, `unclassified` nghĩa là không nhận diện được từ khóa. Tích hợp bỏ nội dung gốc.
- `plugin_analysis.report_objects` nhóm các trường theo từng đối tượng JavaScript đơn giản. `argument` gợi ý đối số trực tiếp, `variable_candidate` là biến có thể đã được truyền vào hàm và `nearby` chỉ cho biết vị trí gần nhau. `expression` nghĩa là chưa xác định được giá trị. Phân tích tĩnh có thể bỏ sót tham số hoặc ghép nhầm trường.
- `plugin_analysis.report_expressions` mô tả cách tạo tham số, các phép gán và so sánh có thể liên quan. `v0`, `v1` là tên thay thế trong từng mục. `plugin_analysis.report_calls` liệt kê một số đối số đầu tiên có thể liên quan đến kỳ thống kê. Không dùng các biểu thức này để gửi lệnh.
- Mã `report_code` bằng `"0"` vẫn có thể đi kèm `unrecognized` khi thiếu thông tin để giải mã. Xem `response_shape` để biết kiểu dữ liệu, nhãn kỳ và đơn vị đã nhận diện. Đối chiếu `received_fields` và số kWh cùng kỳ trên ứng dụng trước khi sử dụng kết quả.

## Cài đặt

1. Thêm `https://github.com/binhtph/ha-tsmartlife` vào **HACS → Custom repositories**, chọn **Integration**, tải Toshiba TSmartLife. Hoặc chép thư mục `custom_components/tsmartlife` vào `/config/custom_components/` để có tệp `/config/custom_components/tsmartlife/manifest.json`.
2. Khởi động lại Home Assistant. Vào **Settings → Devices & services → Add integration → Toshiba TSmartLife**.
3. Nhập thông tin TSmartLife trong giao diện Home Assistant. HA lưu tài khoản và mật khẩu trong config entry để gia hạn phiên. Bảo vệ bản sao lưu và chỉ chia sẻ dữ liệu chẩn đoán đã kiểm tra.
4. Chọn tủ và bật **Thử đọc thống kê điện năng từ cloud**. Nếu bỏ chọn, tích hợp vẫn truy vấn trạng thái tủ.

## Đối chiếu báo cáo

Xem cảm biến **Trạng thái báo cáo điện năng** và thuộc tính `report_code`, `received_fields`, `temperature_query`. Cảm biến kết nối phản ánh trạng thái trong danh sách thiết bị của cloud. Nhiệt độ cần có phản hồi đồng bộ cho truy vấn trạng thái.

| Trạng thái | Ý nghĩa |
|---|---|
| available | Đã đọc được ít nhất một tổng điện năng kèm đơn vị hoặc đã quy đổi theo hệ số xác nhận. Đối chiếu đúng kỳ trên ứng dụng trước khi dùng với Energy Dashboard. |
| needs_confirmation | Có thống kê tuần, cần đối chiếu số kWh của ứng dụng trong Configure. Tích hợp tiếp tục cập nhật. |
| rejected, unrecognized | Cloud từ chối hoặc định dạng chưa hỗ trợ. Tích hợp tạm dừng kỳ đó tới khi bạn tải lại, trừ trường hợp đang chờ dữ liệu trong các bản ghi theo ngày hoặc tháng. |
| route_unavailable | Mã 40404, có khả năng gateway chưa hỗ trợ đường dẫn báo cáo. Tích hợp tạm dừng truy vấn báo cáo cho đến khi tải lại. |
| empty, connection_error | Thiếu dữ liệu hoặc yêu cầu thất bại. Tích hợp thử lại ở kỳ tiếp theo. |
| disabled | Đã tắt tính năng thử nghiệm khi cài đặt. |

Các trường chưa có dữ liệu hiển thị unavailable. Cảm biến số lượt và số giây mở cửa chỉ hoạt động nếu báo cáo hợp lệ trả về các trường tương ứng. Các giá trị được đọc từ cloud, không sử dụng số ước tính Powercalc.

Trong **Settings → Devices & services → Toshiba TSmartLife**, chọn **⋮ → Download diagnostics**. Khi báo lỗi, cung cấp phiên bản HA, mã báo cáo, các nhãn chẩn đoán và phần `response_shape`. Giữ riêng mật khẩu, token, số serial và mã thiết bị.

## Development

Run `python -m unittest discover -s tests -v` with `midea-lan==2026.12.0`. On Linux with Python 3.14 and Home Assistant 2026.12.2, run `python tests/ha_smoke.py` for a temporary HA instance with mocked cloud calls. The example response fields in the tests are synthetic. See [midea-lan](https://github.com/wuwentao/midea-lan) for the underlying cloud and CA clients.
