import asyncio
import websockets
import base64
import cv2
import numpy as np

# Set up the video writer (MP4 format)
fourcc = cv2.VideoWriter_fourcc(*'mp4v')
out = None

async def handle_stream(websocket):
    global out
    print("Spectacles connected to stream!")
    
    try:
        async for message in websocket:
            # Decode the Base64 string sent from Lens Studio
            img_data = base64.b64decode(message)
            np_arr = np.frombuffer(img_data, np.uint8)
            frame = cv2.imdecode(np_arr, cv2.IMREAD_COLOR)
            
            if frame is not None:
                # Initialize the video writer dynamically based on the incoming frame size
                if out is None:
                    h, w = frame.shape[:2]
                    out = cv2.VideoWriter('spectacles_raw_feed.mp4', fourcc, 15.0, (w, h))

                # Write to video file and optionally display it
                out.write(frame)
                cv2.imshow("Spectacles Live Feed", frame)
                
                # Press 'q' in the video window to quit early
                if cv2.waitKey(1) & 0xFF == ord('q'):
                    break
                    
    except websockets.exceptions.ConnectionClosed:
        print("Spectacles disconnected.")
    finally:
        if out is not None:
            out.release()
        cv2.destroyAllWindows()
        print("Video saved as spectacles_raw_feed.mp4")

async def main():
    # 0.0.0.0 listens on all network interfaces. 
    # Make sure your computer's firewall allows traffic on this port.
    async with websockets.serve(handle_stream, "0.0.0.0", 8765):
        print("Python Server started. Waiting for Spectacles on port 8765...")
        await asyncio.Future()

if __name__ == "__main__":
    asyncio.run(main())





"""
import asyncio
import websockets
import base64
import cv2
import numpy as np

# Set up the video writer (AVI format with XVID codec for Windows reliability)
fourcc = cv2.VideoWriter_fourcc(*'XVID')
out = None

async def handle_stream(websocket):
    global out
    print("Spectacles connected to stream!")
    
    try:
        async for message in websocket:
            # Decode the Base64 string sent from Lens Studio
            img_data = base64.b64decode(message)
            np_arr = np.frombuffer(img_data, np.uint8)
            frame = cv2.imdecode(np_arr, cv2.IMREAD_COLOR)
            
            if frame is not None:
                # Initialize the video writer dynamically based on the incoming frame size
                if out is None:
                    h, w = frame.shape[:2]
                    out = cv2.VideoWriter('spectacles_raw_feed.avi', fourcc, 15.0, (w, h))
                    print("First frame received! File creation started...")

                # Write to video file and optionally display it
                out.write(frame)
                cv2.imshow("Spectacles Live Feed", frame)
                
                # Press 'q' in the video window to quit early
                if cv2.waitKey(1) & 0xFF == ord('q'):
                    break
                    
    except websockets.exceptions.ConnectionClosed:
        print("Spectacles disconnected.")
    finally:
        if out is not None:
            out.release()
        cv2.destroyAllWindows()
        print("Video saved as spectacles_raw_feed.avi")

async def main():
    # 0.0.0.0 listens on all network interfaces. 
    async with websockets.serve(handle_stream, "0.0.0.0", 8765):
        print("Python Server started. Waiting for Spectacles on port 8765...")
        await asyncio.Future()

if __name__ == "__main__":
    asyncio.run(main())
    
"""