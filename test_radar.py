import math
import unittest
from types import SimpleNamespace as Obj
from unittest.mock import MagicMock
import overlays
import radar
import wolf


def car(idx, x=0, z=0, y=0, yaw=0, group=b"GT3"):
    return Obj(mID=idx,mIsPlayer=idx==0,mInGarageStall=False,
               mPos=Obj(x=x,y=y,z=z),mVehicleClass=group,
               mOri=[Obj(z=-math.sin(yaw)),Obj(z=0),Obj(z=math.cos(yaw))])


class RadarTests(unittest.TestCase):
    def test_local_axes_and_range(self):
        player=car(0)
        garage=car(3,1)
        garage.mInGarageStall=True
        cars=[player,car(1,3,-4),car(2,-4,3),garage,car(4,0,-6),car(5,1,0,7)]
        results=radar.contacts(player,cars,5)
        self.assertEqual([(o["x"],o["ahead"]) for o in results],[(-3,4),(4,-3)])
        player=car(0,yaw=math.pi/2)
        obj=radar.contacts(player,[car(1,4,2)],6)[0]
        self.assertEqual((obj["x"],obj["ahead"]),(-2,4))

    def test_fast_positions_and_scoring_fallback(self):
        result=radar.contacts(car(0),[car(1,3),car(2,4)],10,
                              [car(0,100),car(1,98,yaw=-math.pi/2)])
        self.assertEqual([r["x"] for r in result],[2,-4])
        self.assertAlmostEqual(result[0]["angle"],math.pi/2,places=3)

    def test_transparent_labels(self):
        c=MagicMock()
        c.display=dict(font="Tahoma",outline="2")
        c.__getitem__.return_value="236"
        opt=overlays.normalize({"radar":{"background":False}})["radar"]
        overlays.draw(c,"radar",wolf.mock(1),[],None,{},True,opt)
        self.assertEqual(c.create_text.call_count,5)
        self.assertEqual(c.create_text.call_args.kwargs["font"][0],"Tahoma")

    def test_class_and_controls(self):
        self.assertEqual([radar.category(n) for n in
                          ("LMGT3","Hyper","LMP2 ELMS","LMP3","GTE","unknown")],
                         ["gt3","hyper","lmp2","lmp3","gte","other"])
        opt=overlays.normalize({"radar":{"radius":150,"gt3":"#aaaaff","lmp2":"bad"}})["radar"]
        self.assertEqual(opt["radius"],60)
        self.assertEqual(opt["lmp2"],radar.COLORS["lmp2"])
        self.assertFalse(opt["on"])
        c=MagicMock()
        c.__getitem__.return_value="236"
        sample=wolf.mock(1)
        sample["nearby"]=radar.contacts(car(0),[car(1,2)],20)
        overlays.draw(c,"radar",sample,[],None,{},True,opt)
        self.assertIn("#aaaaff",[m.kwargs["fill"] for m in c.create_polygon.call_args_list])
        self.assertIn("#ff425c",[m.kwargs["fill"] for m in c.create_line.call_args_list])
        sample["nearby"]=[]
        overlays.draw(c,"radar",sample,[],None,{},True,opt)
        self.assertFalse(c.radar_state[1])

    def test_arc_uses_per_gear_target(self):
        c=MagicMock()
        c.__getitem__.return_value="272"
        s=wolf.mock(1)
        s["gear"]=2
        s["game"]["scoring"].update(limit=8000,rpm=5999,model="Test")
        opt=overlays.normalize({"gear":dict(style="racing",profiles={
            "Test":dict(advanced=True,rpm=[5900,6000])})})["gear"]
        overlays.draw(c,"gear",s,[],None,{},True,opt)
        shades=[m.kwargs["fill"] for m in c.create_line.call_args_list]
        self.assertEqual(shades[:23],list(overlays.ARC_COLORS[:-1]))
        self.assertNotIn(overlays.ARC_COLORS[-1],shades)
        self.assertEqual(len(set(overlays.ARC_COLORS)),24)
