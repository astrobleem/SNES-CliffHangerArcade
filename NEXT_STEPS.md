# Remaining release checks

The automated runs use generated footage, including a full-length MPEG-2 and Ogg conversion. They verify the game tables, controller actions, buffers and packed bytes. Final verification needs a matching capture and a physical cartridge.

- Check the first foot prompt in Casino Heist, the short Rooftops and Castle windows, both accepted choices in Finale and Ending, and the end of the last clip against the source. Two source windows begin 13 disc frames before entry into Castle and Ending. This build opens them at scene entry, including on retries.
- Check scene cuts, deaths and restarts for A/V alignment. Each full clip follows the checked-in death interval. Verify the source origin before applying a global offset.
- Compare smooth gradients and still backgrounds with the converter preview. Check the first frame after a pause, continue and scene change for a flash, missing row or leftover prompt.
- On an NTSC console, use the same verified files for both 16 KiB and 64 KiB cluster tests. Record the cartridge and firmware, repeat the fast Rooftops inputs, then play through the ending. Check initials after a cold boot. Do not assume free space alone predicts read latency.
