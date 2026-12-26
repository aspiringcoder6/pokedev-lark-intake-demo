---
name: requesting-code-review
description: Đánh giá diff theo yêu cầu và tiêu chí nghiệm thu của hồ sơ.
---

# Kiểm tra thay đổi

- Orchestrator quyết định lúc gọi reviewer và cung cấp diff, task, đặc tả và kết quả kiểm tra. Dùng checkout để kiểm chứng bằng quyền đọc của lượt.
- Đối chiếu từng tiêu chí nghiệm thu với diff và kiểm tra lỗi chức năng, dữ liệu, giao diện tương thích, trường hợp biên và test còn thiếu. Không chấp nhận summary thiếu bằng chứng.
- Mỗi finding cần nêu mức độ, vị trí hoặc hành vi cụ thể, ảnh hưởng và đề xuất xử lý. Phân biệt lỗi phải sửa và nhận xét tùy chọn.
- Ghi ghi chú review task vào `documents/review-<task-id>.md`, review tổng thể vào `documents/pr-review.md`, và dùng mẫu bàn giao của bước. Không tự gọi subagent, tạo worktree, bình luận PR hoặc sửa checkout.
