.include "src/config/config.inc"

.struct vars
    brightness ds 4
.endst
		 
;zp-vars
.enum 0
  iterator INSTANCEOF iteratorStruct
  event INSTANCEOF eventStruct
  this INSTANCEOF vars
  zpLen ds 0
.ende

;object class static flags, default properties and zero page 
.define CLASS.FLAGS OBJECT.FLAGS.Present
.define CLASS.PROPERTIES OBJECT.PROPERTIES.isEvent
.define CLASS.ZP_LENGTH zpLen

.base BSL
.bank 0 slot 0

; Each move in game.lua has one input window. Alternative buttons share the
; same destination and deadline. These words belong to the active chapter.
.ramsection "chapter input" bank 0 slot 1
GLOBAL.moveDeadline dw
GLOBAL.moveChoices dw
GLOBAL.acceptedTarget dw
GLOBAL.moveFailed dw
.ends
