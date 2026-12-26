---
name: speckit-tasks
description: Tách kế hoạch thành các task khả thi có phụ thuộc và tiêu chí hoàn thành.
---

# Chia task theo Spec Kit

- Dựa trên đặc tả, kế hoạch và thứ tự user story. Mỗi task có thể bàn giao và kiểm chứng riêng, nêu rõ repo, file liên quan khi đã biết, đầu ra và yêu cầu FR bao phủ.
- Bố trí điều kiện nền trước các task phụ thuộc, rồi sắp theo ưu tiên và đánh dấu việc có thể chạy song song nếu thật sự độc lập. Giữ ID ổn định và kiểm tra đồ thị phụ thuộc.
- Lưu danh sách tổng thể ở `documents/tasks.md`. Nếu bước lập plan chi tiết yêu cầu file theo từng task, dùng `documents/task-<task-id>.md`. Đối chiếu tiêu chí nghiệm thu và cập nhật các điểm chưa rõ.
- Bàn giao theo mẫu của step. Không chạy script prerequisite, hook hoặc chuẩn bị file trong checkout.
