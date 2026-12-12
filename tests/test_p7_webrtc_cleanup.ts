import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import {
  buildRtcConfiguration,
  closePeerConnection,
  formatDurationClock,
  generateInputEventId,
  generateSignalMessageId,
  stopMediaStreamTracks,
} from '../frontend/src/utils/webrtcClient';

// 1. Verify stopMediaStreamTracks stops every track, clears onended, pauses & clears video.srcObject
{
  let stoppedCount = 0;
  let paused = false;
  const fakeTracks = [
    {
      onended: () => {},
      stop() {
        stoppedCount += 1;
      },
    },
    {
      onended: () => {},
      stop() {
        stoppedCount += 1;
      },
    },
  ];
  const fakeStream = {
    getTracks: () => fakeTracks,
  };
  const fakeVideo = {
    srcObject: fakeStream as any,
    pause() {
      paused = true;
    },
  };

  const count = stopMediaStreamTracks(fakeStream, fakeVideo);
  assert.equal(count, 2, 'Expected both media tracks to be stopped');
  assert.equal(stoppedCount, 2, 'Expected track.stop() called on all tracks');
  assert.equal(fakeTracks[0].onended, null, 'Expected onended cleared on track 0');
  assert.equal(fakeTracks[1].onended, null, 'Expected onended cleared on track 1');
  assert.equal(paused, true, 'Expected video element paused during cleanup');
  assert.equal(fakeVideo.srcObject, null, 'Expected video.srcObject nulled during cleanup');
}

// 2. Verify closePeerConnection detaches handlers, stops sender tracks, and closes RTCPeerConnection
{
  let senderStopped = false;
  let closed = false;
  const fakePc = {
    onicecandidate: () => {},
    ontrack: () => {},
    onconnectionstatechange: () => {},
    oniceconnectionstatechange: () => {},
    getSenders: () => [
      {
        track: {
          stop() {
            senderStopped = true;
          },
        },
      },
    ],
    close() {
      closed = true;
    },
  };

  const didClose = closePeerConnection(fakePc);
  assert.equal(didClose, true);
  assert.equal(senderStopped, true, 'Expected RTCPeerConnection sender track stopped');
  assert.equal(closed, true, 'Expected RTCPeerConnection.close() called');
  assert.equal(fakePc.onicecandidate, null);
  assert.equal(fakePc.ontrack, null);
  assert.equal(fakePc.onconnectionstatechange, null);
  assert.equal(fakePc.oniceconnectionstatechange, null);
}

// 3. Verify buildRtcConfiguration defaults to empty local-only ICE servers
{
  const defaultCfg = buildRtcConfiguration(undefined);
  assert.deepEqual(defaultCfg.iceServers, []);

  const customCfg = buildRtcConfiguration({
    iceServers: [{ urls: 'turns:turn.example.invalid:5349', username: '123:sess', credential: 'hmac' }],
  });
  assert.equal(customCfg.iceServers?.length, 1);
}

// 4. Verify tabular-nums duration clock formatting & unique ID generation
{
  assert.equal(formatDurationClock(0), '00:00');
  assert.equal(formatDurationClock(65), '01:05');
  assert.equal(formatDurationClock(3661), '01:01:01');
  assert.notEqual(generateSignalMessageId(), generateSignalMessageId());
  assert.notEqual(generateInputEventId(), generateInputEventId());
}

// 5. Verify zero MediaRecorder usage across Phase 7 WebRTC & UI modules
{
  const filesToCheck = [
    path.resolve('frontend/src/utils/webrtcClient.ts'),
    path.resolve('frontend/src/components/DevicesView.tsx'),
    path.resolve('frontend/src/components/MobileCompanionView.tsx'),
  ];
  for (const fp of filesToCheck) {
    const content = fs.readFileSync(fp, 'utf-8');
    assert.equal(
      /\bnew\s+MediaRecorder\b/.test(content),
      false,
      `Unexpected MediaRecorder instantiation found in ${fp}`
    );
  }
}

console.log('PASS: Phase 7 WebRTC media-track cleanup, ICE config, and no-recording checks passed.');
