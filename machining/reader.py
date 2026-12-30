"""Isolated reference-file extractor, invoked by the protected local API."""
import json
from pathlib import Path
import sys


def main():
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from machining.reference import extract

    task = json.loads(Path('task.json').read_text(encoding='utf-8'))
    try:
        response = {'rows': extract(Path(task['source']), task['name'], task['raw'])}
    except ValueError as exc:
        response = {'error': str(exc)[:240]}
    Path('response.json').write_text(json.dumps(response, ensure_ascii=False), encoding='utf-8')


if __name__ == '__main__':
    main()
