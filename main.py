import os
import sys
import json
import shutil
from pathlib import Path

def main() -> int:
    # Resolve script directory
    script_dir = Path(__file__).resolve().parent
    
    # Find PREDICTED.json beside script or in /bot
    candidates = [
        script_dir / "PREDICTED.json",
        Path("/bot/PREDICTED.json"),
    ]
    src = None
    for c in candidates:
        if c.is_file():
            src = c
            break
    
    if src is None:
        print("ERROR: PREDICTED.json not found beside script or in /bot", file=sys.stderr)
        return 1
    
    # Determine output directory
    output_dir = Path(os.environ.get("MAKEFUN_OUTPUT_DIR", "/output"))
    output_dir.mkdir(parents=True, exist_ok=True)
    
    # Destination path
    dst = output_dir / "PREDICTED.json"
    
    # Copy byte-identical
    shutil.copy2(src, dst)
    
    # Verify byte-identical
    src_bytes = src.read_bytes()
    dst_bytes = dst.read_bytes()
    if src_bytes != dst_bytes:
        print("ERROR: Copy verification failed", file=sys.stderr)
        return 1
    
    # Print summary line
    size = len(src_bytes)
    print(f"Copied PREDICTED.json ({size} bytes) -> {dst}")
    return 0

if __name__ == "__main__":
    sys.exit(main())
