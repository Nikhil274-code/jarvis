"""revised(): which sentences have something taken back. doc = the document's (Test I / section 7), mine = my own unseen ones."""
NOT = [("doc", s) for s in ("And why did you stop?", "Why did you stop?", "Don't stop.", "Tell him to stop.", "Type stop.", "Keep scrolling. I'll tell you when to stop.",
        "Keep going until I say stop.", "What happens if I stop it?", "What would happen if I stopped?", "You stopped too early.", "Stop when you reach the bottom.",
        "Stop.", "Type the word stop.")] + \
      [("mine", s) for s in ("Why did you cancel it?", "How come you didn't leave it open?", "Did you stop the timer?", "Please don't cancel my alarm.",
        "Write cancel in the box.", "Text Diya to stop worrying.", "Ask him not to leave yet.", "Keep reading until I tell you to stop.", "Who told you to stop?",
        "Stop, stop.", "What if I cancel the order?", "Remind me to stop at the bank.", "Say don't panic.", "Never stop the music.", "Why would you leave it like that?")]
YES = [("doc", s) for s in ("Text Mom I will be late, wait, don't send it.", "Tell Dad I'm coming, actually don't send that.", "Text Vivaan see you at 8, cancel that.",
        "Message Kabir the match is off. Never mind, leave it.", "Tell Mom I'm home... hold on, don't.", "Close Spotify, no, close Safari instead.")] + \
      [("mine", s) for s in ("Play the next song, stop, play the previous one.", "Email Tara the file, don't, I'll do it myself.", "Set a timer for ten minutes, cancel that.",
        "Open Notes and Maps, leave Maps.", "Send Diya the photo, hold off.", "Turn the volume up, actually stop.")]
