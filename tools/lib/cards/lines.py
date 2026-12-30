"""A line of output that has another text for the log."""


class Line(str): # a line for the screen, with another text for the log: keys, payments and UIDs do not belong there
    def __new__(cls, text, log):
        line = super().__new__(cls, text)
        line.log = log
        return line
