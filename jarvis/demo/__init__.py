"""Learning by being shown: "watch me", the user does it once, "that's it, start".

    record.py   what the user does, while they asked to be watched, in the app they are in
    steps.py    what was recorded: shrinking the mouse path, the steps in it, their words, which of them are dangerous
    play.py     the player: its own process, alive only while something is played, so nothing Jarvis does can delay a stop
    place.py    which window it belongs in, where a button is now, whether a condition holds
    saved.py    named routines on disk
    read.py     what the user's sentence asks for: the model reads, code holds the numbers to the words
    session.py  one demonstration at a time: what the rest of Jarvis talks to

Nothing here runs or is loaded until the user asks to be watched or to have something played.
"""
