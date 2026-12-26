---
name: openspec-explore
description: Khám phá yêu cầu và tác động thay đổi trước khi chốt đặc tả.
license: MIT
metadata:
  author: openspec
  version: "1.0"
---

# Khám phá thay đổi

- Làm rõ vấn đề cần giải quyết, đối tượng chịu ảnh hưởng và phạm vi. Tách quyết định đã xác nhận khỏi phương án đề xuất.
- Đối chiếu hành vi hiện tại với code và tài liệu có thể đọc. Dùng sơ đồ hoặc trường hợp cụ thể khi giúp người đọc hiểu ràng buộc, trạng thái hay phụ thuộc.
- Chỉ hỏi những quyết định không thể tìm từ dữ liệu. Tổ chức câu hỏi thành nhóm có thể trả lời cùng lúc, kèm phương án gợi ý và lý do.
- Nếu lập ghi chú hoặc vẽ sơ đồ, lưu trong `documents/`. Mọi câu hỏi và kết quả đi theo mẫu của bước. Không gọi OpenSpec CLI, chạy hook, tạo change native hay thực thi thay đổi code.
