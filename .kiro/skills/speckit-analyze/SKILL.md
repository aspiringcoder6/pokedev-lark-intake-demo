---
name: speckit-analyze
description: Đối chiếu đặc tả, kế hoạch và task để phát hiện sai khác.
---

# Đối chiếu spec, plan và task

- Dùng dữ liệu bước hiện tại và các file dossier đã có như `documents/spec.md`, `documents/plan.md`, `documents/tasks.md`. Nếu thiếu tài liệu, ghi rõ giới hạn và vẫn phân tích dữ liệu có sẵn.
- Rà yêu cầu trùng, câu mơ hồ, tiêu chí không kiểm thử được, xung đột thuật ngữ hoặc phạm vi, FR chưa được task bao phủ và phụ thuộc sai.
- Xếp mức độ theo ảnh hưởng tới nghiệm thu, dữ liệu và khả năng triển khai. Mỗi phát hiện chỉ ra căn cứ, artifact hoặc ID liên quan và cách xử lý.
- Nếu tạo báo cáo, ghi vào `documents/plan-review.md`. Không sửa spec/plan trong lượt review, tự bẻ luồng sang sửa task hoặc chạy hook.
