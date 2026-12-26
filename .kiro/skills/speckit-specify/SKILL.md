---
name: speckit-specify
description: Đặc tả một tính năng theo Spec Kit trong workspace của hồ sơ.
---

# Đặc tả theo Spec Kit

- Lấy mục tiêu, phạm vi, vai trò và ràng buộc từ tin nguồn và câu trả lời đã xác nhận. Phân biệt dữ kiện, giả định và câu hỏi mở.
- Viết user story hoặc luồng sử dụng theo thứ tự ưu tiên. Mỗi yêu cầu chức năng có ID ổn định, hành vi quan sát được và tiêu chí nghiệm thu có thể kiểm thử, gồm luồng chính, ngoại lệ và trường hợp biên phù hợp.
- Nêu đối tượng dữ liệu khi cần, quy tắc nghiệp vụ và tiêu chí thành công có thể đo. Tránh khóa thiết kế vào công nghệ khi yêu cầu chưa ra quyết định đó.
- Nếu thiếu thông tin có thể thay đổi phạm vi hay tiêu chí nghiệm thu, trả câu hỏi làm rõ theo mẫu của bước hiện tại. Sau khi đủ thông tin, ghi đặc tả vào `documents/spec.md`. Nếu cần checklist chất lượng, ghi vào `documents/spec-checklist.md`.
- Bàn giao dữ liệu có cấu trúc cho orchestrator. Quy trình này không chạy lệnh Spec Kit, hook, tạo branch hoặc ghi metadata dự án.
