# Intake Desk

Demo tiếp nhận yêu cầu từ một nhóm Lark. Bot làm rõ yêu cầu trong thread, lập kế hoạch, triển khai từng task, review và xử lý PR/merge theo quyền của người tạo hồ sơ. Dashboard hiển thị tin nguồn, hội thoại, các bước xử lý và trang HTML.

Repo chứa orchestrator, giao diện và tài liệu phân tích. Dịch vụ chạy Kiro nằm trong repo runner riêng.

Các util mới cho GitHub và workspace nằm trong package `utils/`:

```text
utils/
  github_auth.py      # GitHub App và token đọc/ghi
  repo_workspace.py   # Service Catalog và checkout riêng theo thread
  lark_permissions.py # danh tính người yêu cầu và cấu hình quyền repo
```

Chạy util bằng `python -m utils.<module>` từ thư mục dự án. Các module cũ giữ nguyên vị trí ở gốc dự án.

## Chạy thử trên máy

Dùng Python 3.12 trở lên. Từ thư mục này, chạy:

```powershell
python app.py
```

Mở [dashboard](http://127.0.0.1:4317/), chọn **Gửi sự kiện thử → Điền ví dụ → Gửi yêu cầu**. Khi trạng thái chuyển sang **Có hồ sơ**, chọn **Mở hồ sơ** hoặc **Tải HTML**. Chế độ mặc định dùng dữ liệu mẫu và chạy offline. Tin tự nhập cho ra bản khung để thử luồng. Tin ví dụ có bộ yêu cầu, tiêu chí nghiệm thu và kế hoạch chi tiết.

## Thử Kiro qua runner

Runner hỗ trợ API key hoặc phiên đăng nhập Kiro đã lưu, kể cả Free. Với login có sẵn trên Windows, `utils.kiro_login.export_login(source, target)` xuất riêng xác thực và profile sang file SQLite ngoài repo; không xuất lịch sử hay session. Đặt `KIRO_LOGIN_DB_FILE` trỏ tới file đó rồi thêm `-f runner/infrastructure/compose.login.yaml` sau file Compose chính. Override mount file read-only vào orchestrator và đặt `KIRO_LOGIN_PATH`. Orchestrator đọc file và cấp `KIRO_LOGIN_JSON` qua env khi tạo container runner. Không mount toàn bộ `.kiro` hoặc thư mục người dùng.

Khi có snapshot, cả `/yeucau` và `/updateCatalog` dùng stored login và không gửi API key cho tiến trình Kiro. Mỗi runner khởi tạo kho đăng nhập riêng, giữ credential đã refresh trong thời gian tồn tại; checkpoint chỉ mang session, không mang kho đăng nhập. `KIRO_TEST_MODEL` vẫn pin model test cho mọi lượt.

Orchestrator cấp `KIRO_API_KEY` hoặc `KIRO_LOGIN_JSON` qua env lúc tạo container, rồi giao lượt Kiro qua WebSocket. Runner dùng xác thực đó cho lượt Kiro, lưu checkpoint và cập nhật catalog. Runner đính kèm đúng skill của lượt và dùng `--resume-id` để mở lại phiên. Với hồ sơ Lark, kết quả được gửi qua MCP `intake/report_decision`. Orchestrator xác thực kết quả và điều phối các bước tiếp theo. Dùng Compose ở phần Service Catalog để thử cả luồng hồ sơ và cập nhật catalog.

## Thử hai container orchestrator và runner

Clone [repo runner](https://github.com/PhamPhuck5/pokedev-agent-runner-demo) vào thư mục `../pokedev-agent-runner`, build image rồi chạy orchestrator pilot:

```powershell
git clone https://github.com/PhamPhuck5/pokedev-agent-runner-demo.git ../pokedev-agent-runner
docker build -t pokedev-agent-runner:pilot ../pokedev-agent-runner
docker compose -f runner/infrastructure/compose.runner-pilot.yaml up --build --abort-on-container-exit --exit-code-from orchestrator
```

Orchestrator tự tạo runner, đợi callback `ready` và WebSocket, gửi `probe`, rồi dọn runner. Pilot chỉ kiểm tra Kiro CLI khởi chạy được và workspace ghi được.

## Chạy từ nhóm Lark

1. Tạo custom app riêng cho demo trong [Lark Developer Console](https://open.larksuite.com/app). Bật Bot, cấp quyền nhận tin @mention trong nhóm và gửi tin dưới danh nghĩa bot. Chỉ chạy một consumer cho app demo.
2. Sao chép cấu hình mẫu. Điền `LARK_APP_ID`, `LARK_APP_SECRET` và `KIRO_API_KEY` vào `.env`. Giới hạn theo nhóm bằng `LARK_CHAT_ID` nếu cần. Dashboard hiển thị ID nhóm trong chi tiết sự kiện.

   ```powershell
   Copy-Item .env.example .env
   ```

3. Cấu hình GitHub App và đường dẫn PEM như phần Service Catalog. Khởi động [dashboard live](http://127.0.0.1:4319/) từ checkout orchestrator.

   ```powershell
   docker build -t pokedev-agent-runner:pilot ../pokedev-agent-runner
   docker compose --env-file .env -f runner/infrastructure/compose.catalog.yaml up --build
   ```

4. Trong Lark Developer Console, chọn **Receive events through long connection** và thêm event `im.message.receive_v1` trong **Events & Callbacks**. Phát hành phiên bản của bot và thêm bot vào nhóm đã cấu hình. [Thiết lập nhận và gửi sự kiện Lark](https://open.larksuite.com/document/uAjLw4CM/ukTMukTMukTM/event-subscription-guide/event-subscriptions/faq)
5. Trong nhóm, gửi `@TênBot /yeucau CLB cần một trang đăng ký lịch trực theo tuần...` để mở yêu cầu. Nêu đây là chức năng mới hay thay đổi chức năng hiện có và mô tả hiện trạng nếu liên quan.
6. Trả lời câu hỏi làm rõ trong đúng thread và @mention bot. Khi bot đưa các phương án thiết kế, gửi `/chon A` hoặc mã tương ứng để tiếp tục lập kế hoạch.
7. Bot gửi tiến độ và link HTML. Nếu cần approve trước merge, người tạo hồ sơ @mention bot và gửi `/chot` tại điểm chờ đó. Hồ sơ cũ và chế độ chỉ lập kế hoạch giữ các cổng xác nhận/lựa chọn trước đây để tương thích.

Mỗi yêu cầu chỉ thuộc một thread Lark, mỗi thread chỉ có một hồ sơ. Gửi `/yeucau` bằng tin mới ngoài thread để mở yêu cầu; lệnh này bên trong thread bị bỏ qua. Các tin bổ sung, `/chot` và `/chon` chỉ xử lý cho hồ sơ gắn với thread đó. App lưu liên kết theo nhóm và thread trong SQLite, giữ nguyên sau khi khởi động lại và bỏ qua tin có ID mâu thuẫn giữa các hồ sơ. Nội dung bổ sung vẫn được xem là điều chỉnh hồ sơ hiện tại; app không tự tách yêu cầu mới bằng AI.

### Các bước phân tích khi nhận từ Lark

- **Đặc tả.** Backend cung cấp skill của cả Spec Kit và OpenSpec, yêu cầu Kiro chọn nhánh theo căn cứ hội thoại: Spec Kit cho phạm vi mới độc lập, OpenSpec cho thay đổi hệ thống hiện có. Danh sách skill theo bước nằm trong [skill-steps.json](skill-steps.json).
- **Làm rõ.** `grill-me` chuyển tiếp sang dependency `grilling`; backend đưa cả hai vào prompt cùng các skill nghiệp vụ và điều tra lỗi. Lệnh xác nhận gắn với nội dung bot vừa gửi. Nếu người dùng bổ sung nội dung, app đánh giá lại yêu cầu.
- **Ảnh hưởng và phương án.** Hai lượt phân tích kỹ thuật và nghiệp vụ/kiểm thử chạy lần lượt, sau đó skill thiết kế đối chiếu kết quả để đề xuất phương án. App lưu phương án và lệnh lựa chọn trong SQLite, nên người dùng có thể trả lời sau khi app khởi động lại. ECC, AI4RE và ACE cũ không còn được nạp vào các lượt mới.
- **Kế hoạch.** Kiro nhận phương án đã chọn cùng skill chia task, `writing-plans`, `qa-test-planner` và skill rà soát kế hoạch. Backend kiểm tra mã FR, mã T, độ phủ và thứ tự phụ thuộc trước khi lưu HTML. Các bước cấu hình không tạo thêm lượt gọi model; chúng được gắn vào các lượt hiện có qua `bindings`.

### Skill local và chọn chủ động theo bước

Các package nằm trong `.kiro/skills/<name>/`; `grilling` được liệt kê trực tiếp cùng `grill-me` trong config. Phần triển khai bổ sung `test-driven-development`, `verification-before-completion` và `receiving-code-review` từ Superpowers, kèm license. Các command Spec Kit được đóng gói thành skill riêng. Có thể sửa nội dung skill trực tiếp; lượt gọi tiếp theo sẽ đọc bản mới.

`skill-steps.json` có hai phần:

- `steps`: danh sách skill và instruction cho từng bước `clarify`, `specify`, `design`, `tasks`, `test_plan`, `review_plan`, `task_plans`, `implement`, `fix_task`, `review_task`, `review_pr`.
- `bindings`: gắn các lượt model hiện tại (`routing`, `specification`, `impact-code`, `impact-requirements`, `options`, `planning`) vào một hoặc nhiều bước trên.

Backend chọn skill **trước mỗi lần gọi**, nạp trực tiếp Markdown của các package đã chọn vào prompt và gắn các URI `skill://` tương ứng vào profile runtime. Khi resume session, lịch sử cũ vẫn còn; prompt mới chỉ định nhóm skill đang áp dụng. Thay đổi danh sách trong JSON có hiệu lực ở lượt tiếp theo, không cần sửa Python hay khởi động lại app.

Mỗi lần khởi động `app.py` (kể cả qua `start_live.py`), app tự tạo hoặc cập nhật `.kiro/agents/intake-dossier.json` theo config mới nhất. App đồng bộ danh sách skill, bỏ các skill đã gỡ khỏi config và giữ các thiết lập profile khác. Không cần chạy lệnh cấu hình riêng. Profile local dùng được ở lần mở phiên Kiro tiếp theo. App tự sinh profile riêng trong workspace của từng hồ sơ với resources của đúng lượt gọi. Agent phân tích vẫn chỉ trả JSON. Backend tạo profile triển khai/review riêng theo từng lượt; không cho agent tự điều phối subagent hoặc tự push/merge.

Profile lập hồ sơ nhận mô tả repo từ Service Catalog. Profile triển khai được đọc workspace, sửa các repo được cấp và chạy đúng lệnh kiểm tra đã khai báo; reviewer dùng profile chỉ đọc và session riêng. Git commit/push, tạo PR và merge do backend thực hiện. Tài liệu task, bằng chứng kiểm tra, review và PR được bổ sung vào HTML hiện có.

### GitHub App và hai util token

Đặt `GITHUB_APP_ID`, `GITHUB_APP_CLIENT_ID`, `GITHUB_APP_PRIVATE_KEY_PATH` trong `.env`. PEM phải nằm ngoài repository, ví dụ `%LOCALAPPDATA%\pokedev-lark-intake-demo\secrets\github-app.pem`. `.env` và `*.pem` được ignore. Với nhiều installation, đặt thêm `GITHUB_INSTALLATION_ID`; khi chỉ có một installation, backend tự tìm ID.

`utils/github_auth.py` cung cấp `create_read_token(app)` và `create_write_token(app)`. Hai util yêu cầu subset `contents: read` hoặc `contents: write`; GitHub write bao gồm read. Token được cache trong bộ nhớ, cấp lại trước khi hết hạn. Luồng phân tích đọc GitHub qua MCP gateway; token GitHub và PEM ở backend. Token không nằm trong prompt, URL Git, database hoặc manifest workspace.

Có thể kiểm tra hai util bằng các lệnh dưới đây; mặc định chỉ in quyền và thời hạn, không in token:

```powershell
.\.venv\Scripts\python.exe -m utils.github_auth read
.\.venv\Scripts\python.exe -m utils.github_auth write
```

Nếu cần xuất token để dùng riêng, thêm `--output .env.github-read` hoặc `--output .env.github-write`. Util chỉ tạo file mới và không ghi đè `.env` đang có.

Kiro dùng các tool đọc GitHub qua MCP gateway trong phạm vi GitHub App installation và sửa code trong workspace riêng của thread. Backend giữ token `contents:write` và `pull_requests:write` theo từng repo được phép để push, tạo và merge PR. `GITHUB_REPOSITORIES` giới hạn danh sách ứng viên trong Service Catalog, còn việc cấp quyền ghi dùng allow list của người tạo hồ sơ.

### Bàn giao kết quả agent qua một tool MCP

Trong luồng Lark, backend cung cấp đúng một tool: `intake/report_decision(lark_thread_id, decision)`. `decision` chứa object theo mẫu của bước đang chạy: chọn repo, routing, specification/câu hỏi làm rõ, hai báo cáo ảnh hưởng, phương án, plan tổng thể, plan task, triển khai/sửa task và review task/PR. Backend đăng ký lượt gọi vào bảng `agent_invocations` trước khi gọi Kiro, gồm hồ sơ, thread, bước, task/lượt review và trạng thái. Agent không truyền bước và không quyết định bước tiếp theo.

Tool kiểm tra thread theo lượt được cấp, validate dữ liệu theo bước lưu trong DB rồi lưu quyết định. Payload sai được trả lỗi để agent sửa và gọi lại. Gửi lại cùng quyết định trong lượt đó không ghi thêm; gửi quyết định khác sau khi đã nhận bị từ chối. Các thread có kênh riêng và xử lý song song. Hết lượt, kênh bị đóng. Chỉ kết quả tool được chấp nhận mới dùng để tiếp tục workflow; văn bản trả lời cuối của Kiro không được dùng thay thế. Nếu agent kết thúc mà chưa gọi tool hợp lệ thì bước thất bại. Runner dùng Kiro headless; chế độ mô phỏng không có thread Lark vẫn dùng đầu ra JSON cũ.

Runner chạy MCP adapter stdio từ `runner/agent_decision_mcp.py` và gửi kết quả về endpoint điều khiển riêng của orchestrator. URL và khóa của lượt gọi được truyền qua môi trường tiến trình. Profile chứa tên biến. `/chot` và approve từ người dùng vẫn do backend nhận từ Lark và kiểm tra người tạo hồ sơ.

### Đánh giá sau plan: có nên triển khai ngay

Trước plan chi tiết task, bước `implementation_readiness` đọc specification, plan tổng thể, đánh giá trước đó và codebase để nhận xét riêng domain và tech. Domain liệt kê các feature, độ gắn kết của phạm vi và feature nền cần làm trước; tech liệt kê thành phần, API/dữ liệu/tích hợp và phụ thuộc kỹ thuật. Không dùng số task như số feature và không có ngưỡng số lượng cố định.

Kết quả đi qua cùng tool `report_decision`, gồm `domain` và `tech`, mỗi phần có `implement_now`, `reason`, `scope`, `prerequisites`. Backend chỉ chuyển sang plan task khi cả hai đồng ý và không còn prerequisite. Nếu một bên đề xuất chưa làm ngay, xuất hồ sơ/plan cùng đánh giá trong HTML và thông báo Lark; lưu outcome `deferred`, không sửa code hoặc tạo PR. Kết quả được lưu để không đánh giá lại khi tiếp tục cùng lượt. Hồ sơ đã bắt đầu các task tiếp tục từ task đang dở.

### Service Catalog và workspace Lark

Khi chạy Lark với GitHub App, app đọc Service Catalog từ `SERVICE_CATALOG_PATH`, mặc định là `.runtime/service-catalog.json`. Dùng [file mẫu](service-catalog.example.json) nếu muốn khai báo tay. Mỗi repo có tên `owner/repo`, mô tả, chức năng (`features`) và luồng chính (`flows`). GitHub App phải truy cập được repo trong catalog. Có thể dùng `GITHUB_REPOSITORIES` để giới hạn tập ứng viên. Chạy `python -m utils.repo_workspace` để kiểm tra catalog.

**Cập nhật qua Lark.** Trong Admin, cấp **Cập nhật Service Catalog** cho người dùng. Sau đó người đó chỉ gửi `@bot /updateCatalog`. Orchestrator tạo runner cho lượt update, agent đọc repo và gọi tool MCP `catalog/update_catalog`. Backend xác thực rồi ghi catalog. Khi một lượt đang chạy, bot trả báo bận ngay. Luồng này không dùng hàng đợi hồ sơ. `GITHUB_REPOSITORIES` giới hạn repo được quét khi có cấu hình. Nếu quá trình đọc hoặc kiểm tra thất bại, app giữ catalog cũ. Lượt chọn repo mới đọc catalog đã ghi, còn hồ sơ đã chọn repo giữ dữ liệu đã lưu.

Để thử luồng live với runner Docker, build image runner như hướng dẫn pilot. Cấu hình Lark, GitHub App và `KIRO_API_KEY` trong `.env`, rồi cung cấp đường dẫn PEM cho Compose qua `CATALOG_GITHUB_APP_PEM_FILE`:

```powershell
docker compose --env-file .env -f runner/infrastructure/compose.catalog.yaml up --build
```

Compose chạy adapter Docker để thử. SQLite, catalog và bản lưu phiên nằm trong `.runtime/catalog-orchestrator`. Checkout nằm trong volume workspace và mỗi runner chỉ gắn thư mục hồ sơ của mình. Dừng listener Lark cũ trước khi bật cùng bot. Dashboard/Admin ở `127.0.0.1:4319`. Chỉ orchestrator có Docker socket. Runner cập nhật catalog dùng token GitHub chỉ đọc và workspace tạm.

Khi chuyển hồ sơ đang dở từ cấu hình cũ, chuyển cả checkout theo thread, gồm `.git` và file chưa commit, sang volume workspace. Backend đối chiếu commit gốc trước khi cập nhật đường dẫn đã lưu. Phiên Kiro local cũ có thể tạo lại từ hội thoại và checkpoint của hồ sơ.

Khi nhận `/yeucau`, orchestrator gửi catalog hiện tại trong trường `candidates` qua WebSocket. Sau khi xác thực lựa chọn từ MCP, orchestrator clone các repo đã chọn vào workspace của hồ sơ. Các lượt phân tích, triển khai, review và lệnh kiểm tra dùng workspace đó trên cùng runner. Quyền ghi GitHub và quyết định PR/merge thuộc orchestrator. File JSON là nguồn Service Catalog hiện tại. MCP Gateway là phần tích hợp sau.

Khi cần người dùng trả lời, runner lưu phiên trước khi orchestrator đưa câu hỏi vào hàng gửi. Sau khi Lark xác nhận gửi, orchestrator bắt đầu đếm `RUNNER_GATE_WAIT_SECONDS` (mặc định 3 giờ). Nếu runner đã bị thu hồi, lần trả lời sau tạo runner mới và khôi phục phiên trước callback `ready`. Hồ sơ hoàn tất thì runner được thu hồi.

```text
/app/workspaces/
  threads/<chat_id>/<thread_id>/
    workspace.json                            # repo đã chọn và commit gốc
    repos/<owner>/<repo>/                      # checkout riêng, dùng lại ở các lượt sau
```

Có thể đổi thư mục gốc bằng `REPOSITORY_ROOT`. Hồ sơ đã có manifest tiếp tục từ checkout hiện tại. Các thư mục `main` và index từ lần chạy cũ vẫn nằm trên đĩa cho tới khi được dọn riêng.

### Link HTML trong Lark

Bot kèm link HTML theo cổng dashboard đang chạy. Link local mở được trên máy chạy demo.

Để người nhận mở hồ sơ từ máy khác, đặt `PUBLIC_BASE_URL` thành origin HTTPS mà họ truy cập được. Trỏ reverse proxy của origin đó tới `127.0.0.1:4318` rồi khởi động lại app. Cổng này phục vụ đường dẫn `/reports/<id>.html`. Dashboard live và API dùng cổng `4319` khi chạy `start_live.py`.

Người có link có thể đọc hồ sơ demo. Dùng tin nhắn thử nếu phục vụ hồ sơ qua một địa chỉ công khai. Có thể tải file HTML để xem độc lập với app.

### Admin: quyền theo người yêu cầu Lark

Người dùng gửi tin nhắn `@bot /ghidanh` trong nhóm Lark để ghi danh vào Admin. Lệnh này chỉ lưu danh tính, không tạo hồ sơ, không gọi Kiro và không chuẩn bị repo/workspace. Gửi lại lệnh cập nhật tên mà không xóa quyền đã lưu. User đã mở yêu cầu trước đó vẫn xuất hiện như trước.

App dùng `open_id` gọi API Contact lấy tên Lark, hiển thị tên cùng Open ID trên Admin. Cần bật quyền lấy thông tin cơ bản người dùng (`contact:user.base:readonly`) và cấp phạm vi truy cập Contact phù hợp trong Lark Developer Console theo yêu cầu API Get user. Nếu chưa có quyền hoặc Lark không trả tên, vẫn ghi danh bằng Open ID; sau khi cấp quyền có thể gửi lại `/ghidanh` để cập nhật tên.

Nút **Admin** trên dashboard mở `/admin`. Trang này quản lý **allow list repo được ghi** cho từng người dùng. Tự nhập `owner/repo` hoặc chọn project từ danh sách gợi ý, thêm/bỏ repo rồi lưu. Quyền đọc luôn có toàn bộ repo; danh sách trống chỉ có nghĩa là chưa cấp quyền ghi repo nào. Backend dùng allow list để giới hạn repo agent được sửa và repo được commit/push/merge. Kiểm tra lại quyền trước các thao tác ghi. Không dùng allow list này để giới hạn quyền đọc.

Đăng nhập Admin bằng tài khoản cố định trong `.env`, có thể khai báo nhiều tài khoản:

```dotenv
ADMIN_ACCOUNTS=[{"taikhoan":"admin","matkhau":"thay-mat-khau"},{"taikhoan":"admin2","matkhau":"thay-mat-khau-khac"}]
```

Khởi động lại app sau khi sửa danh sách. Không cấu hình tài khoản thì không thể truy cập Admin. Trang Admin và các API xem/sửa quyền yêu cầu phiên đăng nhập; cookie có `HttpOnly`, `SameSite=Strict`. Phiên hết hạn sau 8 giờ, bị hủy khi đăng xuất hoặc khởi động lại app. Các tài khoản đều quản trị cùng trang quyền; dashboard thông thường vẫn mở như trước.

Khi nhận yêu cầu Lark mới, app lưu người gửi theo `tenant_key` và `sender_id.open_id`. Admin hiển thị ID người đã mở yêu cầu, số yêu cầu và allow list quyền ghi đã lưu; reply trong thread ghi nhận người trả lời riêng, không đổi người mở yêu cầu. Những hồ sơ cũ chưa lưu danh tính không được tự gán cho người khác. Danh sách repo lấy từ cấu hình GitHub hiện có; trang Admin cùng phạm vi localhost với dashboard và không được phục vụ qua listener chỉ dành cho HTML báo cáo.

## Vòng đời dữ liệu

`start_live.py` lưu sự kiện, hội thoại và hàng đợi trong `.runtime/intake-live.sqlite3`. Chế độ mô phỏng dùng `.runtime/intake.sqlite3`. Event ID và message ID chống xử lý lại cùng một tin. App tiếp tục hỏi đáp sau khi khởi động lại với cùng database. Hồ sơ cập nhật vẫn dùng cùng đường dẫn HTML. Nếu app dừng khi đang gửi, dashboard ghi nhận kết quả chưa xác nhận để đối chiếu với thread Lark.

Mặc định có 4 worker (`INTAKE_WORKERS` hoặc `app.py --workers`). Các thread khác nhau được xử lý đồng thời; mỗi hồ sơ/thread chỉ có một lượt đang chạy. Tin đến giữa lượt được lưu chờ, không mở thêm lượt Kiro chạy chồng. Tin nhận yêu cầu, câu hỏi và kết quả được gửi tuần tự trong cùng thread.

Schema gồm `requests`, `steps`, `lark_turns`, `lark_skill_gates`, `kiro_sessions` và hai bảng cho Admin: `lark_users`, `lark_repo_permissions`. `requests.workflow_json` lưu bước, kết quả để tiếp tục và mốc input đã dùng. Mỗi lần gọi model đều gửi prompt tới phiên Kiro; không tra cache câu trả lời theo prompt. `processed_sequence`, `claimed_sequence` và `in_flight` quản lý tin chờ và lượt đang chạy. Hồ sơ mới dùng luồng triển khai chỉ chờ người ở làm rõ specification và approve trước merge; `/chot` ở bước merge chỉ nhận từ người tạo hồ sơ. Khi đang triển khai hoặc đã hoàn tất, các mention khác không khởi chạy lại hồ sơ. Các hồ sơ cũ giữ đầu vào trước đây: mở yêu cầu, trả lời câu hỏi, `/chot`, `/chon A`, chỉnh nội dung tại điểm chờ hoặc sau báo cáo. Chỉnh hồ sơ sử dụng nội dung đã có và nhánh đã chọn để rà lại hồ sơ; kết quả phân tích/phương án/kế hoạch sau đó được tạo lại từ hồ sơ đã xác nhận. Không thêm luồng chat hoặc lệnh hỏi tiến độ.

Để chạy lại một yêu cầu đang ở trạng thái **Lỗi**, dừng demo rồi chạy `python start_live.py --retry <request-id>` trong môi trường đã cấu hình. Lượt phân tích bị gián đoạn được khôi phục khi khởi động lại bình thường.

### Sau plan: triển khai, review và merge

Hồ sơ Lark mới khi chạy với GitHub được đánh dấu `pipeline_version: 2`. Không tự triển khai lại các hồ sơ cũ chỉ vì app khởi động lại hoặc có người mention. Trước khi chạy, thêm các repo được ghi vào allow list của người tạo hồ sơ ở Admin.

Luồng: plan tổng thể → plan chi tiết từng task và đánh giá cần approve → triển khai tuần tự → reviewer độc lập → commit → push nhánh `pokedev/<request-id>` → tạo/đánh giá PR → approve nếu cần → merge. Một hồ sơ có thể có PR ở nhiều repo. Agent sửa code trong checkout của thread.

Mỗi task có tối đa **3 lượt review tổng cộng**, bao gồm lần đầu. Findings và kết quả kiểm tra được đưa lại cho implementer ở lượt sửa. Hết 3 lượt vẫn chưa đạt thì dừng, thông báo lỗi, không tạo hoặc merge PR. Kết quả review tổng thể PR chưa đạt cũng chặn merge. Runner chạy các lệnh kiểm tra theo plan và gửi kết quả về orchestrator.

Cờ cần approve lấy từ plan task và được đối chiếu lại với file đã sửa: thay đổi liên quan auth/security/permission/migration/SQL hoặc `.github/` cần người tạo hồ sơ approve. Chỉ `/chot` trong đúng thread, đúng người tạo hồ sơ, đúng điểm chờ mới được nhận. Backend đối chiếu HEAD của PR và gửi SHA đó khi merge; PR bị sửa commit sau review không tự merge.

Checkpoint lưu trong `requests.workflow_json.execution`: plan task, lượt sửa/review, kết quả kiểm tra, commit, PR, approval và session riêng theo vai trò/task/lượt. Tiếp tục từ phần đã lưu khi app khởi động lại; không chạy lại task đã đạt hoặc tạo lại PR đã có. Các PR merge lần lượt và lưu kết quả từng repo để đối chiếu nếu một repo gặp lỗi.

HTML được lưu tại `documents/<request-id>.html` trong workspace và trong SQLite, phục vụ qua `/reports/<request-id>.html`. Tin tiến độ được xếp vào outbox hiện có, giữ thứ tự theo thread; luồng gửi Lark riêng tiếp tục gửi tiến độ ngay cả khi toàn bộ worker triển khai đang bận.

### MCP Gateway riêng

Compose chạy thêm service `mcp-gateway` trên mạng nội bộ, không mở cổng ra host. Ba nhóm MCP GitHub, `intake/report_decision` và `catalog/update_catalog` đều chuyển lời gọi qua gateway trước khi backend xử lý. WebSocket điều khiển và tool local Kiro giữ nguyên.

Backend đăng ký route cho từng lượt, gắn với IP runner đã được Docker kiểm tra. Runner chỉ nhận URL và credential gateway của route đó. Gateway giữ credential gọi backend; GitHub App PEM và installation token vẫn chỉ nằm ở backend. Backend xác thực gateway bằng control key riêng và đối chiếu danh tính runner được chuyển tiếp. Gọi trực tiếp backend không được chấp nhận khi bật gateway. Route bị thu hồi khi lượt kết thúc; backend cũng hủy invocation và grant GitHub.

Gateway không có bảng quyền riêng. Admin, allow list ghi theo người tạo `/yeucau`, quyền đọc toàn bộ repo installation và quyền cập nhật catalog giữ nguyên. `report_decision` vẫn kiểm tra đúng thread, invocation, bước trong DB và dữ liệu quyết định; `update_catalog` vẫn kiểm tra quyền hiện hành trước khi lưu. Runner nhận năm tool GitHub đọc. Tạo PR/merge vẫn do backend thực hiện theo review/approve và HEAD hiện có; clone/push của backend giữ nguyên.

Compose tự cấu hình `MCP_GATEWAY_URL`, `MCP_GATEWAY_KEY_FILE` và volume control key; không cần thêm key vào `.env`. Khi chạy thủ công, đặt hai biến này và cho gateway/backend dùng chung control key. Origin backend mặc định là `http://orchestrator` với cổng 8766 cho hồ sơ và 8765 cho catalog. Không đặt hai biến này thì các bài test và chế độ chạy trực tiếp vẫn dùng callback nội bộ.
