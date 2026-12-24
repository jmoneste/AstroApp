import asyncio

import numpy as np
import pytest

from astroapp import focus
@pytest.fixture(autouse=True)
def preview_settings(monkeypatch):
    monkeypatch.setattr(focus,"preview_white_balance_enabled",lambda _:False)


def test_focus_sweep_requires_both_sides():
    assert focus.focus_minimum([{"position":x,"hfd":float(x+1),"roundness":.8} for x in range(8)]) is None
    samples=[{"position":x,"hfd":2+(x-110)**2/100,"roundness":.9} for x in range(90,131,10)]
    assert focus.focus_minimum(samples)==110


@pytest.mark.parametrize("bayer,best_position",[(None,1000),("RGGB",1000),("RGGB",1180),("RGGB",820)])
def test_autofocus_starts_four_steps_out_and_verifies_minimum(monkeypatch,bayer,best_position):
    position=1000
    moves=[]
    frames=[]
    y,x=np.mgrid[:160,:160]

    class Focuser:
        maximum=2000
        async def move(self,target,stop):
            nonlocal position
            position=target
            moves.append(target)

    class Camera:
        url="indi"
        base="/camera/"
        async def write(self,method,**params):
            assert method=="startexposure"
        async def read(self,method):
            assert method=="imageready"
            return True

    async def image(*args):
        frames.append(position)
        # Stellar flux stays approximately constant as focus changes.
        sigma=1.65+abs(position-best_position)/35
        signal=22000/(sigma**2)*np.exp(-((x-82.2)**2+(y-81.7)**2)/(2*sigma**2))
        if bayer:
            phase=(y%2)*2+x%2
            data=np.take([1500,200,250,100],phase)+signal*np.take([.55,1.,1.,.7],phase)
        else:
            data=130+signal
        return data.astype(np.uint16)

    monkeypatch.setattr(focus,"run",focus.FocusRun())
    monkeypatch.setattr(focus.local_indi,"camera_image",image)
    cmd=focus.FocusCommand(server=1,camera=1,focuser=2,step=35,action="autofocus")
    asyncio.run(focus.execute(cmd,Camera(),Focuser(),position,(160,160,65535,bayer)))
    assert moves[0]==1140
    assert frames[0]==1000
    assert focus.run.state["state"]=="Completed", focus.run.state
    assert abs(position-best_position)<8
    assert focus.run.state["star"]["roundness"]==pytest.approx(1,abs=.05)


def test_focus_loop_queues_motion_between_exposures(monkeypatch):
    monkeypatch.setattr(focus,"run",focus.FocusRun())
    monkeypatch.setattr(focus.acquisition.coordinator,"mount_job","focus")
    focus.run.state={"state":"Exposing","action":"loop","camera":2,"focuser":3,"position":100,"maximum":150}
    command=focus.FocusCommand(server=1,camera=2,focuser=3,action="move",direction=-1,step=10)
    result=asyncio.run(focus.start(command))
    assert result["state"]=="Exposing"
    assert focus.run.queued_position==90
    with pytest.raises(focus.HTTPException,match="previous focuser move"):
        asyncio.run(focus.start(command))


@pytest.mark.parametrize("bayer",[None,"RGGB"])
def test_backlash_calculation_recovers_mechanical_play(monkeypatch,bayer):
    position = 1000
    optical_position = 1000.
    play = 24.
    y, x = np.mgrid[:160, :160]

    class Focuser:
        maximum = 2000
        async def move(self, target, stop):
            nonlocal position, optical_position
            position = target
            optical_position = float(np.clip(optical_position, target-play/2, target+play/2))

    class Camera:
        url = "indi"
        base = "/camera/"
        async def write(self, method, **params):
            assert method == "startexposure"
        async def read(self, method):
            assert method == "imageready"
            return True

    async def image(*args):
        sigma = np.sqrt(1.6**2+((optical_position-1000)/24)**2)
        signal=22000/sigma**2*np.exp(-((x-82.2)**2+(y-81.7)**2)/(2*sigma**2))
        phase=(y%2)*2+x%2
        data=np.take([1500,200,250,100],phase)+signal*np.take([.55,1.,1.,.7],phase) if bayer else 130+signal
        return data.astype(np.uint16)

    monkeypatch.setattr(focus, "run", focus.FocusRun())
    monkeypatch.setattr(focus.local_indi, "camera_image", image)
    command = focus.FocusCommand(server=1,camera=1,focuser=2,step=25,action="backlash")
    asyncio.run(focus.execute(command,Camera(),Focuser(),position,(160,160,65535,bayer)))
    assert focus.run.state["state"] == "Completed", focus.run.state
    result = focus.run.state["backlash_result"]
    assert result["steps"] == pytest.approx(play, abs=5)
    assert result["recommended"] >= play
    assert position == 1000

def test_autofocus_returns_from_sampled_flank_with_unconfigured_backlash(monkeypatch):
    position, optical_position = 1000, 1000.
    y,x = np.mgrid[:160,:160]

    class Focuser:
        maximum = 2000
        async def move(self,target,stop):
            nonlocal position,optical_position
            position=target
            optical_position=float(np.clip(optical_position,target-24,target+24))

    class Camera:
        url="indi"
        base="/camera/"
        async def write(self,*args,**kwargs): pass
        async def read(self,*args): return True

    async def image(*args):
        sigma=np.hypot(1.6,(optical_position-1000)/22)
        return (130+22000/sigma**2*np.exp(-((x-82.2)**2+(y-81.7)**2)/(2*sigma**2))).astype(np.uint16)

    monkeypatch.setattr(focus,"run",focus.FocusRun())
    monkeypatch.setattr(focus.local_indi,"camera_image",image)
    command=focus.FocusCommand(server=1,camera=1,focuser=2,step=20,action="autofocus")
    asyncio.run(focus.execute(command,Camera(),Focuser(),position,(160,160,65535,None)))
    assert focus.run.state["state"]=="Completed",focus.run.state
    assert optical_position==pytest.approx(1000,abs=6)
