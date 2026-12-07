Use `keep find-frames ITEM_ID --intent TEXT` to locate actual visual subjects, not
just transcript mentions. Requires ffmpeg and a verified vision-capable model.
Accepts --format jpg|png (jpg), --max-frames, --cookies-file, --library,
--agent-provider, --model, --reasoning-effort and --json. Python await
find_visual_frames(...) additionally accepts injected intelligence.

Captions, chapters and coarse evenly spaced samples narrow candidates. Actual image
bytes are shown through AgentRequest.images; refined frames are inspected again.
Only verified matches enter assets/moments/ and Saved Moments with captions/deep-links.
Returns FindFramesResult: frames, inspected_candidates, summary, not_found_reason,
model and effort. No visual matches saves nothing. Per-user visual_coarse_candidates
(default 9) controls coarse coverage; max_frames limits saved results, not inspection.
-V / --version prints the version.