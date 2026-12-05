// SPDX-License-Identifier: Apache-2.0
#pragma once
#include "real_pins.hpp"
#include "prelude_observer.hpp"
#include <ostream>
namespace normal_bridge {
inline fd::Sector initial_sector() {
    fd::Sector s{}; for (unsigned i=0;i<8;++i) s[i]=0x1021324354657687ULL+0x10101ULL*i;
    return s;
}

// Owned by one isolated scenario. No event supplied by the driver can set a
// fixture permission; installation requires a physical grant handshake.
class Bridge {
    enum class Step { Open, Driven, Sampled, Failed };
    Step step_=Step::Open;
    fd::Scheduler driver_{4};
    std::ostream &raw_, &markers_;
    Frame frame_{};
    fd::Actions actions_{};
    unsigned warm_=0, stable_=0, edge_=0, transfers_=0, stores_=0;
    bool started_=false;
    std::array<std::uint32_t,16> latest_{};

    void marker(const char* kind) {
        markers_<<"{\"edge\":"<<edge_<<",\"kind\":\""<<kind<<"\"}\n";
        need(bool(markers_),"cannot write normal fixture marker");
    }
    void store_marker(const fd::Store& observed) {
        markers_<<"{\"edge\":"<<edge_<<",\"kind\":\"store\",\"ep\":\""
                <<observed.port/4<<':'<<observed.port%4<<"\",\"addr\":"<<observed.addr<<",\"data\":[";
        for(unsigned k=0;k<8;++k) {if(k)markers_<<','; markers_<<observed.data[k];}
        markers_<<"]}\n"; need(bool(markers_),"cannot write fixture store marker");
    }

    template<class Harness> void install_and_store(Harness& h) {
        using S=p2::MoesiStable;
        need(!actions_.store || frame_.transfer,"store without accepted physical grant");
        if (!frame_.transfer) return;
        const auto& [port,g]=*frame_.transfer;
        const unsigned die=port/4, local=port%4;
        need(transfers_<3,"extra accepted grant");
        const auto& exp=fd::Requests[transfers_];
        need(port==exp.port && g.txn_id==exp.id && g.addr==exp.addr,"unexpected physical transfer");
        auto expected_bytes=transfers_==0?initial_sector():fd::pattern(transfers_==2);
        need(g.data==expected_bytes,"ordinary grant did not return previously stored bytes");
        const bool write=exp.op==fd::Op::GetM;
        need(bool(actions_.store)==write,"store action and accepted permission disagree");
        // Inspect actual fixture peers BEFORE the golden model sees the grant:
        // the golden grant function may normalize its own shadow state.
        for (unsigned p=0;p<8;++p) {
            const auto& line=h.l1(p/4,p%4,g.addr);
            if (!write && p==fd::B)
                need(line.state==S::MOESI_O && line.dirty && line.data==g.data,"source did not retain a dirty owned copy");
            else
                need(line.state==S::MOESI_I && !line.dirty,"peer/requester not invalid before physical grant");
        }
        // Only this receiving physical fixture slot changes here. Snoop endpoints
        // in the existing harness (not this bridge) must have updated other slots.
        h.update_l1(die,local,g.addr,g.grant_state,g.data,false);
        const auto& installed=h.l1(die,local,g.addr);
        need(installed.state==g.grant_state && installed.data==g.data && !installed.dirty,"grant installation failed");
        if (actions_.store) {
            const auto& want=*actions_.store;
            need(want.port==port && want.addr==g.addr && installed.state==S::MOESI_M,"store without addressed writable L1");
            // Store is an ordinary operation on the software L1 at the DUT core
            // endpoint, not a DUT store instruction/hidden write. Re-read all lanes.
            h.update_l1(die,local,g.addr,installed.state,want.data,true);
            const auto& got=h.l1(die,local,g.addr);
            need(got.state==S::MOESI_M && got.dirty,"fixture store not resident/dirty");
            fd::Store observed{port,static_cast<unsigned>(g.addr),got.data};
            driver_.confirm_store(edge_,observed); store_marker(observed); ++stores_;
        }
        ++transfers_;
    }
    template<class Harness> void final_ownership(Harness& h) const {
        using S=p2::MoesiStable;
        need(transfers_==3 && stores_==2,"wrong normal transfer/store count");
        for (unsigned p=0;p<8;++p) {
            const auto& l=h.l1(p/4,p%4,fd::Address);
            if(p==fd::A || p==fd::B) {
                need(l.state==(p==fd::A?S::MOESI_S:S::MOESI_O) &&
                     l.dirty==(p==fd::B) && l.data==fd::pattern(true),"final fixture data or ownership");
            } else need(l.state==S::MOESI_I && !l.dirty,"unexpected extra sharer");
        }
    }
public:
    Bridge(std::ostream& raw,std::ostream& marks):raw_(raw),markers_(marks) {
        need(&raw!=&marks && raw.rdbuf() && marks.rdbuf() && raw.rdbuf()!=marks.rdbuf(),
             "raw and action streams must differ");
    }
    bool done() const {return step_==Step::Open && driver_.done();}
    unsigned edges() const {return edge_;}
    // Read-only observer tap. No change to setup stimulus, raw-v2 sampling or scheduler.
    normal_prelude::BridgeRise prelude_checkpoint() const {return {warm_,stable_,started_};}

    void drive(const Dies& ds,std::size_t request_queues) {
        need(step_==Step::Open && !driver_.done(),"duplicate or late drive");
        apply(ds,started_?driver_.drive():fd::Drive{},request_queues);
        step_=Step::Driven;
    }
    void before_rise(const Dies& ds,std::size_t all_queues) {
        need(step_==Step::Driven,"missing drive or duplicate pre-edge sample");
        step_=Step::Failed; // terminal unless the whole pre-edge callback succeeds
        need(ds[0] && ds[1],"null fixture endpoint"); // no pair of public interfaces to sample
        const auto settled=settle_low(ds);
        const ordinary_raw::Pair sampled{ordinary_raw::freeze(*ds[0]),ordinary_raw::freeze(*ds[1])};
        ordinary_raw::write(raw_,std::uint64_t(warm_)+edge_,started_,started_?edge_:warm_,all_queues,settled,sampled);
        need(settled==ordinary_raw::Settle::FixedPoint, "not a settled pre-rising sample");
        frame_=capture(sampled,edge_,all_queues);
        if (started_) {
            actions_=driver_.sample(frame_.sample);
        } else {
            need(!frame_.sample.reset && !frame_.sample.alarm && !frame_.transfer,"reset/alarm/transfer in primary setup");
        }
        step_=Step::Sampled;
    }
    template<class Harness> void after_rise(const Dies& ds,Harness& h) {
        need(step_==Step::Sampled,"missing rising edge or pre-edge sample");
        step_=Step::Failed; // a failed post-edge action must not be repeated
        need(ds[0]->clk && ds[1]->clk,"missing rising edge or pre-edge sample");
        if (!started_) {
            need(++warm_<=220,"no quiescent baseline after link training");
            const auto& q=frame_.sample.quiet;
            if(q.idle) stable_=(stable_ && q.stamp==latest_)?stable_+1:1; else stable_=0;
            latest_=q.stamp;
            started_=stable_>=4; // exclude training and setup from the traced epoch
        } else {
            install_and_store(h);
            if(actions_.phase) marker("phase");
            if(actions_.drain) {final_ownership(h); marker("drain");}
            if(actions_.end) {final_ownership(h); marker("end");}
            ++edge_;
        }
        step_=Step::Open;
    }
};
} // namespace normal_bridge
