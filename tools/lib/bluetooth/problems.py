"""Why a Bluetooth run could not start or go on, with the exit code the command gives for it:
0 done, 1 the run or its cleanup failed, 2 wrong input, 3 not possible here, 4 in use, 130 stopped."""
DONE, FAILED, INVALID, UNAVAILABLE, BUSY, STOPPED = 0, 1, 2, 3, 4, 130


class Problem(Exception):
    """text is for the screen, reason is a code for the record"""
    code = FAILED

    def __init__(self, text, reason='failed'):
        super().__init__(text)
        self.reason = reason


class Invalid(Problem):
    code = INVALID

    def __init__(self, text, reason='invalid_input'):
        super().__init__(text, reason)


class Unavailable(Problem):
    code = UNAVAILABLE

    def __init__(self, text, reason='unavailable'):
        super().__init__(text, reason)


class Busy(Problem):
    code = BUSY

    def __init__(self, text, reason='in_use'):
        super().__init__(text, reason)


class StorageFailed(Problem):
    """The evidence or the journal cannot be written, so nothing more may be changed."""
    def __init__(self, text, reason='evidence_not_saved'):
        super().__init__(text, reason)


class Gone(Problem):
    """The adapter or the dongle is not there any more."""
    def __init__(self, text='The Bluetooth adapter is gone.', reason='adapter_lost'):
        super().__init__(text, reason)
