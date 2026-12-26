---
name: speckit-plan
description: Thiết kế và lập kế hoạch triển khai dựa trên đặc tả.
---

# Thiết kế theo Spec Kit

- Dựa vào đặc tả, tiêu chí nghiệm thu, ràng buộc và phần code đã kiểm chứng. Phân biệt dữ kiện với điều cần xác minh.
- So sánh phương án theo tương thích, độ phức tạp, cách kiểm thử, rủi ro migration và phụ thuộc. Giải thích phương án đề xuất bằng căn cứ cụ thể.
- Nếu bước hiện tại yêu cầu thiết kế, lưu `documents/design.md`. Nếu là bước lập kế hoạch, lưu `documents/plan.md`, gồm phạm vi, thay đổi chính, thứ tự triển khai, kiểm chứng và rollback nếu cần.
- Khi thực sự cần tài liệu bổ sung, dùng `documents/research.md`, `documents/data-model.md`, `documents/contracts/` hoặc `documents/quickstart.md`. Ghi rõ câu hỏi chưa có căn cứ thay vì tuyên bố đã giải quyết.
- Bàn giao theo mẫu của orchestrator. Không chạy script setup, hook hoặc ghi file vào checkout.
