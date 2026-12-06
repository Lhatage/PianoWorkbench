"""Recognition data for the single input currently open in the desktop app."""
import hashlib
from pathlib import Path


def file_digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').digest()


class ReadData:
    def __init__(self, title):
        self.title = title
        self.scores = {}
        self.layouts = {}
        self.page_digests = {}
        self.exact_preview = None
        self.sections = None
        self.parts = {}
        self.performance = None
        self.ensemble = None

    def section(self, first, last, title):
        key = first, last
        if key not in self.parts:
            self.parts[key] = ReadData(title)
        return self.parts[key]

    def score(self, key, job, update, read):
        from scores import from_json
        if key in self.scores:
            raw, files = self.scores[key]
            update('正在复用当前文件的读谱数据…')
            for relative, contents in files:
                target = job / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(contents)
            return from_json(raw)

        score = read()
        if score.origin.startswith('Audiveris'):
            score.title = self.title
        # Only the exported MusicXML is needed to recover printed coordinates.
        # Each operation owns its scratch directory and a mutable Score.
        files = [(p.relative_to(job), p.read_bytes())
                 for out in job.glob('omr-*') for p in out.rglob('*')
                 if p.suffix.lower() in ('.mxl', '.musicxml') and p.is_file()]
        self.scores[key] = score.dump(), files
        return score


class ReadSession:
    def __init__(self):
        self.clear()

    def clear(self):
        self.path = self.digest = self.data = self.token = None

    def select(self, source):
        path = Path(source).resolve()
        if self.path != path:
            self.clear()
        digest = file_digest(path)
        if self.digest != digest:
            self.path, self.digest = path, digest
            self.data = ReadData(path.stem)
            self.token = object()
        return self.data

    def annotated(self, path, before, after):
        # write_practice checks all unannotated pages and atomically replaces
        # the original. Carry notes forward only across that exact revision.
        if self.path == path and self.digest == before:
            self.digest = after
