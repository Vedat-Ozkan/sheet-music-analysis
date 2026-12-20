class UserError(ValueError):
    pass


class NothingToDraw(UserError):
    pass


class UnknownView(UserError):
    pass
