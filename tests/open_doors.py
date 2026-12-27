from engine import jobs, notes, render, verovio_workers


def draft(*args):
    render.settle_numbers = lambda root: False
    render.refuse_staves_that_cannot_be_drawn = lambda text: None
    return jobs.draft(*args)


def checks_of_notes(*args):
    notes.long_entry = lambda text: None
    return jobs.checks_of_notes(*args)


def draft_without_part_writing(*args):
    jobs.part_writing.as_text = None
    return jobs.draft(*args)


def fill_memory():
    return len(bytearray(verovio_workers.MEMORY))
