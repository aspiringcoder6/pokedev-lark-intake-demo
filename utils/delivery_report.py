"""Append escaped task plans, review evidence and PR results to the dossier HTML."""

from html import escape
import json


def delivery_report(html, execution):
    readiness = execution.get('readiness')
    assessment = ''
    if readiness:
        assessment = '<h3>Đánh giá có nên triển khai ngay</h3>'
        for axis, title in (('domain', 'Domain'), ('tech', 'Tech')):
            result = readiness[axis]
            scope_label = 'Feature cần làm' if axis == 'domain' else 'Thành phần kỹ thuật'
            assessment += ('<article><h4>' + title + ' · '
                           + ('Nên triển khai ngay' if result['implement_now'] else 'Chưa nên triển khai ngay')
                           + '</h4><p>' + escape(result['reason']) + '</p><h5>' + scope_label
                           + f' ({len(result["scope"])})</h5><ul>'
                           + ''.join('<li>' + escape(item) + '</li>' for item in result['scope'])
                           + '</ul><h5>Cần hoàn thành trước</h5><ul>'
                           + ''.join('<li>' + escape(item) + '</li>' for item in result['prerequisites'])
                           + '</ul></article>')
    rows = []
    for task in execution.get('tasks', []):
        plan = task['plan']
        steps = ''.join('<li>' + escape(value) + '</li>' for value in plan['steps'])
        criteria = ''.join('<li>' + escape(value) + '</li>' for value in plan['acceptance'])
        reviews = []
        for round_, run in task['runs'].items():
            review = run.get('review', {})
            reviews.append(f'<h4>Review lượt {escape(round_)}</h4><p>{escape(review.get("summary", "Chưa có kết quả"))}</p>'
                           + '<ul>' + ''.join('<li>' + escape(item) + '</li>' for item in review.get('findings', [])) + '</ul>'
                           + '<details><summary>Bằng chứng kiểm tra</summary><pre>'
                           + escape(json.dumps(run.get('checks', []), ensure_ascii=False, indent=2)) + '</pre></details>')
        rows.append(f'<article><h3>{escape(plan["id"])} · {escape(task["status"])}</h3>'
                    + '<p>Repo: ' + escape(', '.join(plan['repositories'])) + '</p>'
                    + '<h4>Plan chi tiết</h4><ol>' + steps + '</ol><h4>Nghiệm thu</h4><ul>' + criteria + '</ul>'
                    + '<p>Đánh giá approve: ' + escape(plan['approval_reason']) + '</p>' + ''.join(reviews) + '</article>')
    pulls = ''.join(f'<li>{escape(name)}: <a href="{escape(pull["url"], quote=True)}">PR #{pull["number"]}</a>'
                    f' · {"Đã merge" if pull["merged"] else "Chưa merge"} · <code>{escape(pull["head"])}</code></li>'
                    for name, pull in execution.get('pulls', {}).items())
    final = execution.get('final_review', {})
    section = ('<section id="implementation"><h2>Triển khai và kiểm định</h2><p>Trạng thái: '
               + escape(execution['phase']) + '</p>' + assessment + ''.join(rows)
               + '<h3>Đánh giá PR</h3><p>' + escape(final.get('summary', 'Chưa có kết quả.')) + '</p><ul>'
               + ''.join('<li>' + escape(item) + '</li>' for item in final.get('findings', []))
               + '</ul><ul>' + pulls + '</ul><p>' + escape(execution.get('error', '')) + '</p></section>')
    return html.replace('</main>', section + '</main>', 1)
