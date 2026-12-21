class UserError(ValueError):
    pass


class NothingToDraw(UserError):
    pass


class NoMarkOnThePage(UserError):
    pass


class MarksOnACleanCopy(UserError):
    pass


class UnknownView(UserError):
    pass
