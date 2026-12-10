"""Select project skills explicitly for each model call, including resumed sessions."""

import json
from pathlib import Path
import re


ROOT = Path(__file__).resolve().parent
CONFIG = ROOT / 'skill-steps.json'
SKILLS = ROOT / '.kiro' / 'skills'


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
        folder = root / name
        if not (folder / 'SKILL.md').is_file():
            raise ValueError(f'Không tìm thấy skill {name}/SKILL.md.')
        # Inline Markdown references too: the dossier profile intentionally has no tools.
        for path in sorted(folder.rglob('*.md')):
            instructions.append(f'SKILL {name}/{path.relative_to(folder).as_posix()}\n'
                                + path.read_text(encoding='utf-8'))
    resources = [f'skill://{(root / name / "SKILL.md").as_posix()}' for name in names]
    execution = any(step in {'implementation_readiness', 'task_plans', 'implement', 'fix_task', 'review_task', 'review_pr'} for step in steps)
    boundary = ('Backend điều phối thứ tự task, reviewer riêng, tối đa ba lượt review và quyền merge. '
                'Chỉ dùng công cụ được profile hiện tại cấp. Không tự dispatch subagent, không hỏi thêm điểm approve, '
                'không tự push hoặc merge. Chỉ dẫn skill về dispatch, menu và điều phối nhường cho backend. '
                if execution else
                'Trong demo, chỉ áp dụng phương pháp phân tích; không thực thi CLI, hook, '
                'tạo artifact native, gọi subagent hoặc tự chuyển sang implementation. ')
    guidance = ('CHỈ DÙNG CÁC SKILL CỦA LƯỢT HIỆN TẠI: ' + ', '.join(names)
                + '. Các skill trong lịch sử chỉ là context của lượt cũ. '
                'Khi có hai nhánh, chọn theo routing và nêu căn cứ; không trộn hai quy trình. '
                'Nếu skill ủy quyền cho skill khác đã được đính kèm (như grill-me → grilling), '
                'áp dụng trực tiếp nội dung skill đó, không gọi Skill tool. '
                + boundary +
                'Task và cấu trúc JSON của lượt hiện tại là hợp đồng bàn giao.\n\n')
    return names, guidance + '\n\n'.join(instructions), resources


def agent_for_steps(agent, steps):
    if steps == 'selecting_repos':
        steps = 'routing'
    names, instructions, resources = select_steps(steps)
    selected = dict(agent)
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
