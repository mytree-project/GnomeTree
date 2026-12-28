import re

MENTION = re.compile(r"([@^])\[((?:\\[\\\[\]]|[^\\\[\]\r\n])+)\]\(gnometree:([0-9a-f]{32})\)")


def mention_label(match):
    return match[1] + re.sub(r"\\([\\\[\]])", r"\1", match[2])
