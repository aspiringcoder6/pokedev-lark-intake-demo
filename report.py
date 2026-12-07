from datetime import datetime, timedelta, timezone
from html import escape
from pathlib import Path
from textwrap import shorten

from intake_workflow import ROUTES
from lark_transport import intake_control


REPORT_STYLE = Path(__file__).with_name('web').joinpath('report.css').read_text(encoding='utf-8')


def entries(items):
    if not items:
        return '<p class="empty">Chưa ghi nhận.</p>'
    return '<ul>' + ''.join(f'<li>{escape(item)}</li>' for item in items) + '</ul>'


def render_lark_summary(spec, *, review=None):
    title = shorten(spec['title'], width=160, placeholder='…')
    summary = shorten(spec['summary'], width=1100, placeholder='…')
    requirements = [
        f"• {req['id']} {shorten(req['title'], width=110, placeholder='…')}"
        f" — {shorten(req['acceptance'][0], width=150, placeholder='…')}"
        for req in spec['requirements']
    ]
    plan = [
        f"• {task['id']} {shorten(task['title'], width=110, placeholder='…')}"
        f" — {shorten(task['deliverable'], width=140, placeholder='…')}"
        for task in spec['plan']
    ]
    chosen = []
    if review:
        route = ROUTES[review['routing']['route']]
        option = review['selected_option']['id']
        chosen = ['', f'Hướng {route} · Phương án đã chọn {option}']
    return '\n'.join([
        f'Hồ sơ đã sẵn sàng · {title}', summary, *chosen, '',
        'Yêu cầu chức năng và tiêu chí nghiệm thu', *requirements, '',
        'Kế hoạch thực hiện', *plan, '',
        'Bạn có thể @mention bot trong thread này để bổ sung hoặc chỉnh sửa yêu cầu.',
    ])


def render_intake_review(review):
    route = review['routing']
    name = ROUTES[route['route']]
    assessment = review['assessment']
    selected = review['selected_option']
    options = ''.join(
        f'<article class="entry"><h3>{escape(option["id"])} · {escape(option["title"])}</h3>'
        f'<p>{escape(option["approach"])}</p><p>{escape(option["tradeoffs"])}</p></article>'
        for option in assessment['options']
    )
    impacts = ''.join(
        f'<h3>{label}</h3>{entries(row["findings"])}'
        f'<h4>Rủi ro</h4>{entries(row["risks"])}'
        f'<h4>Dữ liệu cần xác nhận</h4>{entries(row["unknowns"])}'
        f'<h4>Kiểm chứng</h4>{entries(row["verification"])}'
        for label, row in (('Ảnh hưởng kỹ thuật · ECC', review['impacts']['impact-code']),
                           ('Ảnh hưởng yêu cầu · AI4RE', review['impacts']['impact-requirements']))
    )
    return f'''
      <section id="review"><h2>Đánh giá trước khi lập kế hoạch</h2>
        <h3>Hướng đặc tả · {name}</h3><p>{escape(route['reason'])}</p>
        <h4>Căn cứ từ hội thoại</h4>{entries(route['evidence'])}
        <p>Hồ sơ áp dụng hướng dẫn của {name} cho dữ liệu Lark.
           Kiểm tra native và đối chiếu codebase cần thực hiện trên dự án đích.</p>
        {impacts}
        <h3>Phương án · ACE Assess</h3>{options}
        <p>Độ phức tạp · {escape(assessment['complexity'])}</p>
        <p>Đề xuất {escape(assessment['recommended'])} · {escape(assessment['reason'])}</p>
        <p>Phương án đã chọn <strong>{escape(selected['id'])} · {escape(selected['title'])}</strong></p>
      </section>'''


def render_report(spec, job, engine, created, *, review=None):
    title = escape(spec['title'])
    when = datetime.fromisoformat(created).astimezone(timezone(timedelta(hours=7))).strftime('%H:%M, %d/%m/%Y')
    source = 'Lark' if job['source'] == 'lark' else 'Sự kiện mô phỏng'
    author = 'Kiro CLI' if engine == 'kiro' else 'Dữ liệu mẫu'
    answers = [turn['text'] for turn in job.get('dialogue', [])
               if turn['kind'] == 'answer' and not intake_control(turn['text'])]
    supplement = f'<h3>Thông tin người dùng bổ sung</h3>{entries(answers)}' if answers else ''
    requirements = ''.join(f'''
      <article class="entry"><h3><code>{req['id']}</code> {escape(req['title'])}</h3>
      <p>{escape(req['description'])}</p><h4>Tiêu chí nghiệm thu</h4>{entries(req['acceptance'])}</article>
    ''' for req in spec['requirements'])
    plan = ''.join(f'''
      <article class="entry"><h3><code>{task['id']}</code> {escape(task['title'])}</h3>
      <p>{escape(task['description'])}</p><dl><dt>Bàn giao</dt><dd>{escape(task['deliverable'])}</dd>
      <dt>Yêu cầu liên quan</dt><dd>{', '.join(task['requirements'])}</dd>
      <dt>Phụ thuộc</dt><dd>{', '.join(task['depends_on']) or 'Có thể bắt đầu ngay'}</dd></dl></article>
    ''' for task in spec['plan'])
    review_link = '<a href="#review">Đánh giá ảnh hưởng</a>' if review else ''
    review_section = render_intake_review(review) if review else ''
    return f'''<!doctype html>
<html lang="vi">
<head>
  <meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="referrer" content="no-referrer"><meta name="robots" content="noindex, nofollow">
  <title>{title} · Intake Desk</title><style>{REPORT_STYLE}</style>
</head>
<body>
  <header class="page-header"><div class="frame top"><b>Intake Desk</b><span>Hồ sơ yêu cầu</span></div></header>
  <div class="frame layout">
    <aside>
      <nav aria-label="Mục lục"><b>Mục lục</b>
        <a href="#overview">Tổng quan &amp; phạm vi</a><a href="#requirements">Yêu cầu &amp; nghiệm thu</a>
        <a href="#clarifications">Giả định &amp; câu hỏi mở</a>{review_link}<a href="#plan">Kế hoạch thực hiện</a>
        <a href="#source">Tin nhắn nguồn</a>
      </nav>
    </aside>
    <main>
      <header class="hero">
        <p class="context">{source} <span>·</span> {author} <span>·</span> {when} (GMT+7)</p>
        <h1>{title}</h1><p class="summary">{escape(spec['summary'])}</p>
      </header>
      <section id="overview"><h2>Tổng quan và phạm vi</h2>
        <h3>Mục tiêu</h3>{entries(spec['objectives'])}<h3>Người dùng</h3>{entries(spec['users'])}
        <div class="columns"><div><h3>Trong phạm vi</h3>{entries(spec['in_scope'])}</div>
        <div><h3>Ngoài phạm vi</h3>{entries(spec['out_of_scope'])}</div></div>
      </section>
      <section id="requirements"><h2>Yêu cầu và tiêu chí nghiệm thu</h2>{requirements}
        <h3>Yêu cầu phi chức năng</h3>{entries(spec['non_functional'])}
      </section>
      <section id="clarifications"><h2>Giả định và câu hỏi mở</h2>
        <h3>Giả định cần xác nhận</h3>{entries(spec['assumptions'])}
        <h3>Câu hỏi cần làm rõ</h3>{entries(spec['questions'])}<h3>Rủi ro</h3>{entries(spec['risks'])}
      </section>
      {review_section}
      <section id="plan"><h2>Kế hoạch thực hiện</h2>{plan}
        <h3>Kiểm chứng trước khi bàn giao</h3>{entries(spec['verification'])}
      </section>
      <section id="source"><h2>Tin nhắn nguồn</h2><blockquote>{escape(job['message'])}</blockquote>{supplement}</section>
    </main>
  </div>
</body>
</html>'''
