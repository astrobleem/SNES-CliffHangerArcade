# Cliff Hanger runtime

The title menu launches `level1.script` for Arcade or jumps directly to the chosen scene's start script. Both paths set the one-based scene number on entry. `scene_router.script` uses that number as the index of the next scene. After scene eight it transfers control to score entry. The idle demo uses the first scene without a score or credit charge.

`object/script/script.h` loads seven-word event records. The chapter record owns the clip length and default outcome. A direction record carries the valid input in word six and the incorrect input mask in word seven. Bit 1 in word seven hides a second valid input for the same decision. Only the primary event creates a prompt. Its button mask includes both choices.

On a correct press the event saves the success target once and hides the icon. The active chapter plays to the cut. An explicitly wrong input or expired decision uses the failure target. Death clips deduct one attempt and return to the saved restart script. A continue keeps the score and restores six attempts.

The input routine samples port one after DMA and buffers button edges across delayed main loop ticks. Pause limits the input mask to Start and Select. The video player reads sequential MSU records, splits pattern data across two transfers and switches layers after the palette upload. The timing table and event clock both count 24000/1001 Hz playback frames.
