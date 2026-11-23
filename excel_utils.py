"""Excel cell text splitting shared by both pipeline stages."""


def excel_chunks(text, limit=30000):
    if limit < 2 or limit > 32767:
        raise ValueError("UTF-16 chunk limit must be between 2 and 32767")
    chunks, current, size = [], [], 0
    for char in text:
        units = 2 if ord(char) > 0xFFFF else 1
        if size + units > limit:
            chunks.append("".join(current))
            current, size = [], 0
        current.append(char)
        size += units
    return chunks + ["".join(current)]
