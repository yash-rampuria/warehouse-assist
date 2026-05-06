import asyncio
import base64
import time

import cv2
import numpy as np
import websockets

# Set up the video writer (AVI format with XVID codec for Windows reliability)
fourcc = cv2.VideoWriter_fourcc(*"XVID")
out = None


async def handle_stream(websocket):
    global out
    print("Spectacles connected to stream!")
    frame_count = 0
    first_frame_time = None
    last_status_time = 0

    print("sdasdsdasd - Waiting for messages...")

    try:
        async for message in websocket:
            # Commenting out the line below to reduce console spam,
            # but you can uncomment it if you want to see every single message arrive
            print("Received a message from Spectacles.")

            img_data = base64.b64decode(message)
            np_arr = np.frombuffer(img_data, np.uint8)
            frame = cv2.imdecode(np_arr, cv2.IMREAD_COLOR)

            if frame is None:
                print("Received a message, but OpenCV could not decode it into a frame.")
                continue

            now = time.monotonic()

            # Initialize video writer on the first valid frame
            if out is None:
                h, w = frame.shape[:2]
                out = cv2.VideoWriter(
                    "spectacles_raw_feed.avi", fourcc, 15.0, (w, h)
                )
                cv2.namedWindow("Spectacles Live Feed", cv2.WINDOW_NORMAL)
                cv2.resizeWindow("Spectacles Live Feed", w, h)
                first_frame_time = now
                last_status_time = now
                print(
                    f"First frame received! ({w}x{h}) - writing AVI and showing live feed."
                )

            frame_count += 1
            elapsed = max(now - first_frame_time, 0.001)
            fps = frame_count / elapsed

            # Print status every 1 second
            if now - last_status_time >= 1.0:
                print(f"Receiving frames: frame {frame_count}, {fps:.1f} FPS")
                last_status_time = now

            out.write(frame)
            cv2.imshow("Spectacles Live Feed", frame)

            # Press 'q' to quit manually
            if cv2.waitKey(1) & 0xFF == ord("q"):
                print("Live feed window closed by user.")
                break

    # --- NEW LOGGING BLOCK ---
    except websockets.exceptions.ConnectionClosedError as e:
        print(
            f"\n[DISCONNECT] Connection closed unexpectedly by Spectacles. Reason: {e}")
    except websockets.exceptions.ConnectionClosedOK as e:
        print(
            f"\n[DISCONNECT] Connection closed cleanly by Spectacles. Reason: {e}")
    except Exception as e:
        print(f"\n[ERROR] An unexpected error occurred: {e}")

    # This ensures the video saves properly even if the client crashes
    finally:
        print("\nCleaning up connection...")
        if out is not None:
            out.release()
            out = None
        cv2.destroyAllWindows()
        print(f"Done. {frame_count} frames written to spectacles_raw_feed.avi")


async def main():
    # 0.0.0.0 listens on all network interfaces.
    async with websockets.serve(handle_stream, "0.0.0.0", 8765):
        print("Python Server started. Waiting for Spectacles on port 8765...")
        await asyncio.Future()


if __name__ == "__main__":
    asyncio.run(main())


"""

CORRESPONDING JAVASCRIPT FILE WHICH WE USE ON LENS STUDIO TO SEND THE CAMERA FEED TO THIS PYTHON SERVER:

//@input Asset.InternetModule internetModule
//@input Asset.Texture cameraTexture

const WEBSOCKET_URL = "ws://10.106.80.142:8765";

let ws = null;
let isWsOpen = false;
let frameCount = 0;
let isEncoding = false; // Lock to prevent memory overflow

try {
    ws = script.internetModule.createWebSocket(WEBSOCKET_URL);
    ws.onopen  = function()  { 
        print("WebSocket connected! Ready to send data."); 
        isWsOpen = true; 
    };
    ws.onerror = function(e) { print("WebSocket error: " + e); };
    ws.onclose = function()  { 
        print("WebSocket closed."); 
        isWsOpen = false; 
    };
} catch (error) {
    print("Initial setup error: " + error);
}

if (script.cameraTexture) {
    print("Texture linked. Starting Update loop...");
    
    script.createEvent("UpdateEvent").bind(function () {
        // Only run if socket is open and we aren't currently busy encoding
        if (!isWsOpen || isEncoding) return; 

        frameCount++;
        
        if (frameCount % 30 === 0) {
            print("Grabbing frame " + frameCount + " for encoding...");
        }

        isEncoding = true; 
        
        try {
            // Using the native Lens Studio Base64 API
            // Arguments: texture, onSuccessCallback, onFailureCallback, compressionQuality (1=Low), encodingType (1=JPG)
            Base64.encodeTextureAsync(
                script.cameraTexture,
                function (b64) {
                    if (frameCount % 30 === 0) {
                        print("Encoding successful! Sending frame...");
                    }
                    if (ws && isWsOpen) {
                        ws.send(b64);
                    }
                    isEncoding = false; // Unlock for next frame
                },
                function (errorMsg) {
                    print("Error encoding frame: " + errorMsg);
                    isEncoding = false; // Unlock on error
                },
                1, // CompressionQuality.LowQuality
                1  // EncodingType.Jpg
            );
        } catch (e) {
            print("Catch block error: " + e);
            isEncoding = false;
        }
    });
} else {
    print("ERROR: Please assign the Device Camera Texture in the Inspector.");
}


"""
