"""Select project skills explicitly for each model call, including resumed sessions."""

import json
from pathlib import Path
import re


ROOT = Path(__file__).resolve().parent
CONFIG = ROOT / 'skill-steps.json'
SKILLS = ROOT / '.kiro' / 'skills'
DOCUMENTS = 'documents'
SKILL_REFERENCES = {
    'codebase-design': ('DEEPENING.md', 'DESIGN-IT-TWICE.md'),
    'domain-modeling': ('ADR-FORMAT.md', 'GLOSSARY-FORMAT.md'),
    'improve-codebase-architecture': ('HTML-REPORT.md',),
    'qa-test-planner': (
        'references/bug_report_templates.md',
        'references/regression_testing.md',
        'references/test_case_templates.md',
    ),
    'test-driven-development': ('writing-good-tests.md',),
}
DOCUMENT_GUIDANCE = (
    'TÀI LIỆU CỦA HỒ SƠ: ghi bằng write tool vào documents/ ở gốc workspace của hồ sơ. '
    'Áp dụng đường dẫn này cho mọi tài liệu phát sinh từ skill, kể cả khi skill nêu thư mục khác. '
    'Nếu nhiệm vụ hiện tại đã nêu tên file, dùng tên đó thay cho tên mặc định trong skill. '
    'Dùng documents/ của hồ sơ cho đặc tả, kế hoạch, ADR, ghi chú và báo cáo; không ghi chúng vào repo checkout, '
    'thư mục tạm hoặc thư mục Kiro. Chỉ sửa tài liệu có sẵn trong repo nếu task yêu cầu thay đổi tài liệu đó. '
    'Cập nhật file đã có khi cùng chủ đề. Lưu tài liệu trước khi gửi kết quả qua tool bàn giao. '
    'Khi lượt dùng phản hồi JSON trực tiếp, lưu tài liệu trước khi trả JSON. '
    'Kết quả có cấu trúc vẫn theo mẫu của lượt hiện tại.\n\n'
)


def skill_documents(folder):
    folder = folder.resolve()
    for name in ('SKILL.md', *SKILL_REFERENCES.get(folder.name, ())):
        path = (folder / name).resolve()
        if not path.is_relative_to(folder) or not path.is_file():
            raise ValueError(f'Tài liệu skill không hợp lệ: {folder.name}/{name}.')
        yield path


def document_access(agent, *, writable_repos=()):
    paths = [f'{DOCUMENTS}/**']
    paths.extend(f'repos/{name}/**' for name in writable_repos)
    rules = agent.get('permissions', {}).get('rules', [])
    return agent | {
        'tools': list(dict.fromkeys([*agent.get('tools', []), 'read', 'write'])),
        'permissions': agent.get('permissions', {}) | {'rules': [
            {'capability': 'fs_read', 'match': [f'{DOCUMENTS}/**'], 'effect': 'allow'},
            {'capability': 'fs_write', 'match': paths, 'effect': 'allow'},
            {'capability': 'fs_write', 'match': ['**'], 'exclude': paths, 'effect': 'deny'},
            {'capability': 'fs_write', 'match': ['**/.git/**', '**/.kiro/**', '**/.env', '**/*.pem'], 'effect': 'deny'},
            *rules,
        ]},
    }


def select_steps(steps, *, config_path=CONFIG, skill_root=SKILLS):
    config = json.loads(Path(config_path).read_text(encoding='utf-8'))
    if isinstance(steps, str):
        steps = config.get('bindings', {}).get(steps, [steps])
    names = []
    instructions = []
    for step in steps:
        if step not in config['steps']:
            raise ValueError(f'Không có cấu hình skill cho bước {step}.')
        definition = config['steps'][step]
        instructions.append(f'BƯỚC {step}\n{definition["instruction"]}')
        for name in definition['skills']:
            if not re.fullmatch(r'[a-z0-9]+(?:-[a-z0-9]+)*', name):
                raise ValueError(f'Tên skill không hợp lệ: {name}.')
            if name not in names:
                names.append(name)
    root = Path(skill_root).resolve()
    for name in names:
        folder = (root / name).resolve()
        if folder.parent != root:
            raise ValueError(f'Thư mục skill nằm ngoài phạm vi: {name}.')
        for path in skill_documents(folder):
            instructions.append(f'SKILL {name}/{path.relative_to(folder).as_posix()}\n'
                                + path.read_text(encoding='utf-8'))
    resources = [f'skill://{(root / name / "SKILL.md").as_posix()}' for name in names]
    execution = any(step in {'implementation_readiness', 'task_plans', 'implement', 'fix_task', 'review_task', 'review_pr'} for step in steps)
    boundary = ('Backend điều phối thứ tự task, reviewer riêng, tối đa ba lượt review và quyền merge. '
                'Chỉ dùng công cụ được profile hiện tại cấp. Không tự dispatch subagent, không hỏi thêm điểm approve, '
                'không tự push hoặc merge. Chỉ dẫn skill về dispatch, menu và điều phối nhường cho backend. '
                if execution else
                'Chỉ áp dụng phương pháp phân tích; không chạy CLI, hook, '
                'khởi tạo cấu trúc native của skill, gọi subagent hoặc tự chuyển sang implementation. ')
    guidance = (DOCUMENT_GUIDANCE + 'CHỈ DÙNG CÁC SKILL CỦA LƯỢT HIỆN TẠI: ' + ', '.join(names)
                + '. Các skill trong lịch sử chỉ là context của lượt cũ. '
                'Khi có hai nhánh, chọn theo routing và nêu căn cứ; không trộn hai quy trình. '
                'Nếu skill ủy quyền cho skill khác đã được đính kèm (như grill-me → grilling), '
                'áp dụng trực tiếp nội dung skill đó, không gọi Skill tool. '
                + boundary +
                'Task và cấu trúc JSON của lượt hiện tại là hợp đồng bàn giao.\n\n')
    return names, guidance + '\n\n'.join(instructions), resources


def agent_for_steps(agent, steps, *, writable_repos=()):
    if steps == 'selecting_repos':
        steps = 'routing'
    names, instructions, resources = select_steps(steps)
    selected = document_access(agent, writable_repos=writable_repos)
    selected['resources'] = resources
    return selected, instructions, names


def configure_agent():
    from spec import AGENT
    config = json.loads(CONFIG.read_text(encoding='utf-8'))
    _, _, resources = select_steps(list(config['steps']), config_path=CONFIG, skill_root=SKILLS)
    path = ROOT / '.kiro' / 'agents' / f'{AGENT["name"]}.json'
    path.parent.mkdir(parents=True, exist_ok=True)
    agent = json.loads(path.read_text(encoding='utf-8')) if path.exists() else dict(AGENT)
    relative_resources = [resource.replace(f'skill://{ROOT.as_posix()}/', 'skill://') for resource in resources]
    existing = [resource.replace(f'skill://{ROOT.as_posix()}/', 'skill://')
                for resource in agent.get('resources', [])]
    existing = [resource for resource in existing if not resource.startswith('skill://.kiro/skills/')]
    agent['resources'] = list(dict.fromkeys([*existing, *relative_resources]))
    path.write_text(json.dumps(agent, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    return path
