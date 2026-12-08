from bisect import bisect_right
from itertools import accumulate

from PySide6.QtGui import QColor, QSyntaxHighlighter, QTextCharFormat
from pygments.lexers import get_lexer_for_filename
from pygments.token import Comment, Generic, Keyword, Name, Number, String
from pygments.util import ClassNotFound


_COLORS = (
    (Comment.Preproc, "#c586c0"),
    (Comment, "#83a672"),
    (Keyword.Type, "#4ec9b0"),
    (Keyword, "#74aeea"),
    (Name.Class, "#4ec9b0"),
    (Name.Function, "#dcdcaa"),
    (Name.Builtin, "#4ec9b0"),
    (Name.Attribute, "#9cdcfe"),
    (Name.Tag, "#74aeea"),
    (String, "#ce9178"),
    (Number, "#b5cea8"),
    (Generic.Heading, "#75beff"),
)


class SourceSyntax(QSyntaxHighlighter):
    def __init__(self, document, submit):
        super().__init__(document)
        self._submit = submit
        self._source = ("", "")
        self._running = False
        self._runs = []
        self._formats = {}
        for _, color in _COLORS:
            style = QTextCharFormat()
            style.setForeground(QColor(color))
            self._formats[color] = style

    def display(self, filename: str, text: str):
        text = text.replace("\r\n", "\n").replace("\r", "\n")
        source = filename, text
        if source == self._source:
            return
        self._source = source
        self._runs = []
        if self.document().toPlainText() == text:
            self.rehighlight()
        else:
            self.document().setPlainText(text)
        self._request()

    def _request(self):
        source = self._source
        if self._running or not all(source):
            return
        self._running = True

        def done(runs, error):
            self._running = False
            if source != self._source:
                self._request()
            elif error is None:
                self._runs = runs
                self.rehighlight()

        self._submit(lambda: self._highlighted_lines(*source), done, priority=-1)

    @staticmethod
    def _highlighted_lines(filename, text):
        if not filename or not text:
            return []
        try:
            lexer = get_lexer_for_filename(filename, text)
        except ClassNotFound:
            return []
        lines = text.split("\n")
        starts = list(accumulate((len(line) + 1 for line in lines), initial=0))
        # Qt measures columns in UTF-16. Only lines containing non-BMP characters need a lookup.
        columns = {
            row: list(accumulate((1 + (ord(char) > 0xFFFF) for char in line), initial=0))
            for row, line in enumerate(lines) if not line.isascii() and any(ord(char) > 0xFFFF for char in line)
        }
        result = [[] for _ in lines]
        for index, token, value in lexer.get_tokens_unprocessed(text):
            color = next((color for kind, color in _COLORS if token in kind), None)
            if color is None or index >= len(text):
                continue
            row = bisect_right(starts, index) - 1
            column = index - starts[row]
            for part in value.split("\n"):
                if row >= len(lines):
                    break
                if part:
                    end = min(column + len(part), len(lines[row]))
                    if end > column:
                        positions = columns.get(row)
                        left, right = (positions[column], positions[end]) if positions else (column, end)
                        result[row].append((left, right - left, color))
                row += 1
                column = 0
        return result

    def highlightBlock(self, text):
        row = self.currentBlock().blockNumber()
        if 0 <= row < len(self._runs):
            for start, length, color in self._runs[row]:
                self.setFormat(start, length, self._formats[color])
