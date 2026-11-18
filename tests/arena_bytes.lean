import Std.Tactic.BVDecide

namespace ArenaBytes

-- The upper byte offsets and word indices used by arword and arshift.
theorem bounds (o : Nat) (lo : 16777216 ≤ o) (hi : o < 83886080) :
    (o - 16777216) / 8 < 8388608 ∧
    16777216 + 8 * ((o - 16777216) / 8) + o % 8 = o := by omega

def shift (lane : BitVec 3) : BitVec 64 := lane.zeroExtend 64 <<< 3

def getByte (w : BitVec 64) (lane : BitVec 3) : BitVec 8 :=
  (w >>> shift lane).truncate 8

def setByte (w : BitVec 64) (lane : BitVec 3) (v : BitVec 8) : BitVec 64 :=
  (w &&& ~~~((255 : BitVec 64) <<< shift lane)) ||| (v.zeroExtend 64 <<< shift lane)

theorem readWrite (w : BitVec 64) (lane : BitVec 3) (v : BitVec 8) :
    getByte (setByte w lane v) lane = v := by
  unfold getByte setByte shift
  bv_decide

theorem otherLanes (w : BitVec 64) (a b : BitVec 3) (v : BitVec 8) (h : a ≠ b) :
    getByte (setByte w a v) b = getByte w b := by
  unfold getByte setByte shift
  bv_decide

end ArenaBytes
